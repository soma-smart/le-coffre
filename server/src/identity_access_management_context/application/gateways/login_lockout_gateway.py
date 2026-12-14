from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class LoginAttemptDecision:
    """What to do with one attempt at a password.

    ``retry_after_seconds`` is set when the attempt is refused, and is then
    always ``>= 1``. ``slowed_down`` tells a refusal of the email-wide
    slowdown from the lock on one address. ``tripped_slowdown`` marks the one
    attempt that started a slowdown, so its holder is told once, not on every
    later attempt.
    """

    retry_after_seconds: int | None = None
    slowed_down: bool = False
    tripped_slowdown: bool = False

    def __post_init__(self) -> None:
        if self.retry_after_seconds is not None and self.retry_after_seconds < 1:
            raise ValueError(f"LoginAttemptDecision.retry_after_seconds must be >= 1; got {self.retry_after_seconds}")

    @property
    def refused(self) -> bool:
        return self.retry_after_seconds is not None


class LoginLockoutGateway(Protocol):
    """Throttles password attempts, per email and client address.

    Two limits apply. A short lock on one (email, address) pair, so a typo
    streak or a single guesser is stopped without letting anyone else lock the
    account. And a slowdown per email across every address, so spreading the
    guesses over many addresses does not get around the first one; it delays
    attempts rather than refusing them, so the account holder still gets in.

    Time is passed in by the caller (typically via the shared-kernel ``TimeGateway``)
    so this gateway never reads the clock itself.
    """

    def register_attempt(self, email: str, client_ip: str, now: datetime) -> LoginAttemptDecision:
        """Decide on an attempt and, unless refused, count it as a failure.

        Checking and counting are one atomic step: concurrent attempts cannot
        all pass the check before the first failure is recorded. A refused
        attempt is not counted, so retrying early never extends the wait.
        """
        ...

    def record_successful_login(self, email: str, client_ip: str) -> None:
        """Clear this address's count for the email and take the attempt back from the email-wide count."""
        ...
