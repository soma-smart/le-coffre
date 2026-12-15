from collections.abc import Sequence
from datetime import datetime

from identity_access_management_context.application.gateways import (
    LoginAttemptDecision,
    LoginLockoutGateway,
)


def _normalize_email(email: str) -> str:
    return email.strip().lower()


class FakeLoginLockoutGateway(LoginLockoutGateway):
    """In-memory fake for unit-testing use cases that depend on login throttling.

    Tests precondition a refusal with :meth:`force_lock` or :meth:`force_slowdown`
    rather than driving the gateway through repeated failures; call logs let
    tests assert which branch of the use case fired. The counting rules
    themselves are covered against the real adapter.
    """

    def __init__(self) -> None:
        self.attempts: list[tuple[str, str]] = []
        # The (email, address) pairs of each attempt reported as a success.
        self.successful_login_calls: list[tuple[str, str]] = []
        self._admitted: dict[int, list[tuple[str, str]]] = {}
        self._refusals: dict[str, LoginAttemptDecision] = {}
        self._trip_next = False
        self._record_successful_raises: Exception | None = None

    def register_attempt(self, emails: Sequence[str], client_ip: str, now: datetime) -> LoginAttemptDecision:
        keys = sorted({_normalize_email(email) for email in emails})
        for key in keys:
            refusal = self._refusals.get(key)
            if refusal is not None:
                return refusal
        attempt_id = len(self._admitted) + 1
        self._admitted[attempt_id] = [(key, client_ip) for key in keys]
        self.attempts.extend(self._admitted[attempt_id])
        started: tuple[str, ...] = ()
        if self._trip_next:
            self._trip_next = False
            started = tuple(keys)
        return LoginAttemptDecision(attempt_id=attempt_id, slowdown_started_for=started)

    def record_successful_login(self, attempt_id: int) -> None:
        if self._record_successful_raises is not None:
            raise self._record_successful_raises
        self.successful_login_calls.extend(self._admitted[attempt_id])

    # ── Test-only helpers ──────────────────────────────────────────

    def force_lock(self, email: str, retry_after: int) -> None:
        self._refusals[_normalize_email(email)] = LoginAttemptDecision(retry_after_seconds=retry_after)

    def force_slowdown(self, email: str, retry_after: int) -> None:
        self._refusals[_normalize_email(email)] = LoginAttemptDecision(
            retry_after_seconds=retry_after, slowed_down=True
        )

    def trip_slowdown_on_next_attempt(self) -> None:
        self._trip_next = True

    def make_record_successful_raise(self, exc: Exception) -> None:
        """Simulate a broken counter reset on successful logins."""
        self._record_successful_raises = exc
