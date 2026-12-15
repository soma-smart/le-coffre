"""In-memory login throttling, per (email, address) and per email.

State is process-local and not persisted: one uvicorn worker, one replica. A
restart forgets the counts, and the addresses known to have signed in.
The current time is passed in by the caller rather than read here, so the
adapter stays testable without monkeypatching the clock.
"""

from __future__ import annotations

import itertools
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
# An address that signed in to an account is spared that account's slowdown for this long.
KNOWN_ADDRESS_TTL = timedelta(days=30)
# An admitted attempt not reported within this delay stays counted, never as a wrong password.
PENDING_TTL = timedelta(minutes=5)
DEFAULT_MAX_ENTRIES = 10_000
SWEEP_INTERVAL = timedelta(minutes=1)


@dataclass
class _PairEntry:
    last_attempt: datetime
    attempts: int = 0
    locked_until: datetime | None = None


@dataclass
class _EmailEntry:
    # When the last attempt still counted was made: the wait runs from it.
    last_attempt: datetime
    # Every admitted attempt counts as a failure until it proves right.
    failures: int = 0
    # Only the attempts reported wrong: what the holder is told about.
    wrong_passwords: int = 0
    next_allowed_at: datetime | None = None
    announced: bool = False
    # Kept so a success taking back the last attempt runs the wait from the one before.
    last_attempt_id: int | None = None
    previous_attempt: datetime | None = None


@dataclass(frozen=True)
class _PendingAttempt:
    client_ip: str
    registered_at: datetime
    emails: tuple[str, ...]
    counted_on_email: tuple[str, ...]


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
        self._known_until: dict[tuple[str, str], datetime] = {}
        self._pending: dict[int, _PendingAttempt] = {}
        self._attempt_ids = itertools.count(1)
        self._next_sweep_at: datetime | None = None
        self._lock = threading.Lock()

    def register_attempt(self, emails: Sequence[str], client_ip: str, now: datetime) -> LoginAttemptDecision:
        keys = sorted({_normalize_email(email) for email in emails})
        with self._lock:
            self._sweep_if_crowded(now)
            self._drop_settled_attempts(now)

            pairs = {key: self._live_pair((key, client_ip), now) for key in keys}
            # A known address is spared the slowdown: it neither waits for it nor feeds it.
            slowed_keys = [key for key in keys if not self._is_known((key, client_ip), now)]
            email_entries = {key: self._live_email(key, now) for key in slowed_keys}
            refusals = [
                refusal
                for key in keys
                if (refusal := self._refusal(pairs[key], email_entries.get(key), now)) is not None
            ]
            if refusals:
                return max(refusals, key=lambda refusal: refusal.retry_after_seconds or 0)

            attempt_id = next(self._attempt_ids)
            for key in keys:
                self._count_on_pair((key, client_ip), pairs[key], now)
            counted = tuple(key for key in slowed_keys if self._slowdown_threshold)
            for key in counted:
                self._count_on_email(key, email_entries[key], now, attempt_id)
            self._pending[attempt_id] = _PendingAttempt(
                client_ip=client_ip, registered_at=now, emails=tuple(keys), counted_on_email=counted
            )
            return LoginAttemptDecision(attempt_id=attempt_id)

    def record_successful_login(self, attempt_id: int) -> None:
        with self._lock:
            attempt = self._pending.pop(attempt_id, None)
            if attempt is None:
                return
            for key in attempt.emails:
                self._reset_pair((key, attempt.client_ip))
                self._known_until[(key, attempt.client_ip)] = attempt.registered_at + KNOWN_ADDRESS_TTL
            for key in attempt.counted_on_email:
                self._take_back(key, attempt_id)

    def record_failed_login(self, attempt_id: int) -> tuple[str, ...]:
        with self._lock:
            attempt = self._pending.pop(attempt_id, None)
            if attempt is None:
                return ()
            confirmed = []
            for key in attempt.counted_on_email:
                email_entry = self._emails.get(key)
                if email_entry is None:
                    continue
                email_entry.wrong_passwords += 1
                if not email_entry.announced and email_entry.wrong_passwords >= self._slowdown_threshold:
                    email_entry.announced = True
                    confirmed.append(key)
            return tuple(confirmed)

    def record_unchecked_attempt(self, attempt_id: int) -> None:
        with self._lock:
            self._pending.pop(attempt_id, None)

    def tracked_entry_count(self) -> int:
        with self._lock:
            return len(self._pairs) + len(self._emails) + len(self._known_until)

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

    def _is_known(self, key: tuple[str, str], now: datetime) -> bool:
        known_until = self._known_until.get(key)
        if known_until is None:
            return False
        if known_until <= now:
            del self._known_until[key]
            return False
        return True

    @staticmethod
    def _refusal(
        pair: _PairEntry | None, email_entry: _EmailEntry | None, now: datetime
    ) -> LoginAttemptDecision | None:
        pair_wait = _seconds_until(pair.locked_until, now) if pair is not None and pair.locked_until else 0
        email_wait = 0
        if email_entry is not None and email_entry.next_allowed_at is not None and email_entry.next_allowed_at > now:
            email_wait = _seconds_until(email_entry.next_allowed_at, now)
        if not pair_wait and not email_wait:
            return None
        # Both may apply: the longer one is the earliest a retry can pass.
        return LoginAttemptDecision(retry_after_seconds=max(pair_wait, email_wait), slowed_down=email_wait > pair_wait)

    def _count_on_pair(self, key: tuple[str, str], pair: _PairEntry | None, now: datetime) -> None:
        if pair is None:
            pair = self._pairs[key] = _PairEntry(last_attempt=now)
        pair.last_attempt = now
        pair.attempts += 1
        if pair.attempts >= self._max_failures:
            pair.locked_until = now + self._lockout_duration
            pair.attempts = 0

    def _count_on_email(self, key: str, email_entry: _EmailEntry | None, now: datetime, attempt_id: int) -> None:
        if email_entry is None:
            email_entry = self._emails[key] = _EmailEntry(last_attempt=now)
        email_entry.previous_attempt = email_entry.last_attempt if email_entry.failures else None
        email_entry.last_attempt = now
        email_entry.failures += 1
        email_entry.last_attempt_id = attempt_id
        self._refresh_wait(email_entry)

    def _refresh_wait(self, email_entry: _EmailEntry) -> None:
        """Set the wait the current count calls for, from the last attempt still counted."""
        beyond = email_entry.failures - self._slowdown_threshold
        if beyond < 0:
            email_entry.next_allowed_at = None
            return
        # 1 s at the threshold, doubling with each further failure, capped at the lock duration.
        wait = min(timedelta(seconds=2 ** min(beyond, 30)), self._lockout_duration)
        email_entry.next_allowed_at = email_entry.last_attempt + wait

    def _reset_pair(self, key: tuple[str, str]) -> None:
        """Clear the pair's count after a success, keeping the attempts on it still being checked."""
        email, client_ip = key
        still_checked = sum(
            1 for attempt in self._pending.values() if attempt.client_ip == client_ip and email in attempt.emails
        )
        if not still_checked:
            self._pairs.pop(key, None)
            return
        pair = self._pairs.get(key)
        if pair is None or still_checked >= self._max_failures:
            return
        pair.attempts = still_checked
        pair.locked_until = None

    def _take_back(self, key: str, attempt_id: int) -> None:
        email_entry = self._emails.get(key)
        if email_entry is None:
            return
        email_entry.failures = max(0, email_entry.failures - 1)
        if email_entry.last_attempt_id == attempt_id and email_entry.previous_attempt is not None:
            email_entry.last_attempt = email_entry.previous_attempt
            email_entry.last_attempt_id = None
            email_entry.previous_attempt = None
        # Whether it came last or not, the wait is now the one of a count without it.
        self._refresh_wait(email_entry)

    # ── Memory ─────────────────────────────────────────────────────────

    def _drop_settled_attempts(self, now: datetime) -> None:
        """Settle the attempts never reported, oldest first: they stay counted, never as wrong passwords."""
        cutoff = now - PENDING_TTL
        while self._pending:
            attempt_id, attempt = next(iter(self._pending.items()))
            if attempt.registered_at > cutoff:
                return
            del self._pending[attempt_id]

    def _sweep_if_crowded(self, now: datetime) -> None:
        """Drop forgotten entries once the tables grow past ``max_entries``.

        This trigger is not a cap: entries still live (an hour for counts, longer
        for known addresses) are kept, however many there are. Rate-limited: a
        table full of live entries would otherwise be rescanned on every call.
        """
        if len(self._pairs) + len(self._emails) + len(self._known_until) < self._max_entries:
            return
        if self._next_sweep_at is not None and now < self._next_sweep_at:
            return
        self._next_sweep_at = now + SWEEP_INTERVAL
        for key in list(self._pairs):
            self._live_pair(key, now)
        for key in list(self._emails):
            self._live_email(key, now)
        for key in list(self._known_until):
            self._is_known(key, now)
