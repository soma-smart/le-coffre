"""In-memory login throttling, per (email, address) and per email.

State is process-local and not persisted: one uvicorn worker, one replica.
The current time is passed in by the caller rather than read here, so the
adapter stays testable without monkeypatching the clock.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from identity_access_management_context.application.gateways import (
    LoginAttemptDecision,
    LoginLockoutGateway,
)

# A count nobody touched for this long is forgotten, and its entry can be swept.
IDLE_RESET = timedelta(hours=1)
DEFAULT_MAX_ENTRIES = 10_000
SWEEP_INTERVAL = timedelta(minutes=1)


@dataclass
class _PairEntry:
    last_attempt: datetime
    attempts: int = 0
    locked_until: datetime | None = None


@dataclass
class _EmailEntry:
    last_attempt: datetime
    failures: int = 0
    next_allowed_at: datetime | None = None
    tripped: bool = False
    # Kept so a success can take back its own attempt, counted as a failure until then.
    previous_next_allowed_at: datetime | None = None
    last_attempt_tripped: bool = False


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _seconds_until(moment: datetime, now: datetime) -> int:
    return max(1, math.ceil((moment - now).total_seconds()))


class InMemoryLoginLockoutGateway(LoginLockoutGateway):
    """Thread-safe attempt counters with a lock per pair and a slowdown per email."""

    def __init__(
        self,
        max_failures: int,
        lockout_seconds: int,
        email_slowdown_threshold: int = 20,
        max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        if max_failures < 1:
            raise ValueError("max_failures must be >= 1")
        if lockout_seconds < 1:
            raise ValueError("lockout_seconds must be >= 1")
        if email_slowdown_threshold < 0:
            raise ValueError("email_slowdown_threshold must be >= 0 (0 disables the slowdown)")
        self._max_failures = max_failures
        self._lockout_duration = timedelta(seconds=lockout_seconds)
        self._slowdown_threshold = email_slowdown_threshold
        self._max_entries = max_entries
        self._pairs: dict[tuple[str, str], _PairEntry] = {}
        self._emails: dict[str, _EmailEntry] = {}
        self._next_sweep_at: datetime | None = None
        self._lock = threading.Lock()

    def register_attempt(self, emails: Sequence[str], client_ip: str, now: datetime) -> LoginAttemptDecision:
        keys = sorted({_normalize_email(email) for email in emails})
        with self._lock:
            self._sweep_if_crowded(now)

            pairs = {key: self._live_pair((key, client_ip), now) for key in keys}
            email_entries = {key: self._live_email(key, now) for key in keys}
            refusals = [
                refusal for key in keys if (refusal := self._refusal(pairs[key], email_entries[key], now)) is not None
            ]
            if refusals:
                return max(refusals, key=lambda refusal: refusal.retry_after_seconds or 0)

            for key in keys:
                self._count_on_pair((key, client_ip), pairs[key], now)
            started = tuple(key for key in keys if self._count_on_email(key, email_entries[key], now))
            return LoginAttemptDecision(slowdown_started_for=started)

    def record_successful_login(self, email: str, client_ip: str) -> None:
        key = _normalize_email(email)
        with self._lock:
            self._pairs.pop((key, client_ip), None)
            email_entry = self._emails.get(key)
            if email_entry is None:
                return
            email_entry.failures = max(0, email_entry.failures - 1)
            if email_entry.failures < self._slowdown_threshold:
                email_entry.next_allowed_at = None
            else:
                email_entry.next_allowed_at = email_entry.previous_next_allowed_at
            if email_entry.last_attempt_tripped:
                # Its holder was not told yet: that waits for a failure.
                email_entry.tripped = False
                email_entry.last_attempt_tripped = False

    def tracked_entry_count(self) -> int:
        with self._lock:
            return len(self._pairs) + len(self._emails)

    # ── Counting ───────────────────────────────────────────────────────

    def _live_pair(self, key: tuple[str, str], now: datetime) -> _PairEntry | None:
        pair = self._pairs.get(key)
        if pair is None:
            return None
        if pair.locked_until is not None and pair.locked_until <= now:
            del self._pairs[key]
            return None
        if pair.locked_until is None and now - pair.last_attempt >= IDLE_RESET:
            del self._pairs[key]
            return None
        return pair

    def _live_email(self, key: str, now: datetime) -> _EmailEntry | None:
        email_entry = self._emails.get(key)
        if email_entry is not None and now - email_entry.last_attempt >= IDLE_RESET:
            del self._emails[key]
            return None
        return email_entry

    @staticmethod
    def _refusal(
        pair: _PairEntry | None, email_entry: _EmailEntry | None, now: datetime
    ) -> LoginAttemptDecision | None:
        if pair is not None and pair.locked_until is not None:
            return LoginAttemptDecision(retry_after_seconds=_seconds_until(pair.locked_until, now))
        if email_entry is not None and email_entry.next_allowed_at is not None and email_entry.next_allowed_at > now:
            return LoginAttemptDecision(
                retry_after_seconds=_seconds_until(email_entry.next_allowed_at, now), slowed_down=True
            )
        return None

    def _count_on_pair(self, key: tuple[str, str], pair: _PairEntry | None, now: datetime) -> None:
        if pair is None:
            pair = self._pairs[key] = _PairEntry(last_attempt=now)
        pair.last_attempt = now
        pair.attempts += 1
        if pair.attempts >= self._max_failures:
            pair.locked_until = now + self._lockout_duration
            pair.attempts = 0

    def _count_on_email(self, key: str, email_entry: _EmailEntry | None, now: datetime) -> bool:
        """Count the attempt for the email; True when it is the one that starts a slowdown."""
        if not self._slowdown_threshold:
            return False
        if email_entry is None:
            email_entry = self._emails[key] = _EmailEntry(last_attempt=now)
        email_entry.last_attempt = now
        email_entry.failures += 1
        email_entry.previous_next_allowed_at = email_entry.next_allowed_at
        email_entry.last_attempt_tripped = False
        beyond = email_entry.failures - self._slowdown_threshold
        if beyond < 0:
            return False
        # 1 s at the threshold, doubling with each further failure, capped at the lock duration.
        wait = min(timedelta(seconds=2 ** min(beyond, 30)), self._lockout_duration)
        email_entry.next_allowed_at = now + wait
        if email_entry.tripped:
            return False
        email_entry.tripped = True
        email_entry.last_attempt_tripped = True
        return True

    # ── Memory ─────────────────────────────────────────────────────────

    def _sweep_if_crowded(self, now: datetime) -> None:
        """Drop forgotten entries once the tables grow, so random emails cannot fill memory.

        Rate-limited: a table full of live entries would otherwise be rescanned on every call.
        """
        if len(self._pairs) + len(self._emails) < self._max_entries:
            return
        if self._next_sweep_at is not None and now < self._next_sweep_at:
            return
        self._next_sweep_at = now + SWEEP_INTERVAL
        for key in list(self._pairs):
            self._live_pair(key, now)
        for key in list(self._emails):
            self._live_email(key, now)
