from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class LoginAttemptDecision:
    """What to do with one attempt at a password.

    An admitted attempt carries ``attempt_id``, to hand back once it is
    settled: to ``record_successful_login`` or ``record_failed_login`` once the
    password is checked, to ``record_unchecked_attempt`` when it could not be.
    A refused one carries ``retry_after_seconds`` instead, always ``>= 1``, the
    longest wait that applies. ``slowed_down`` tells a refusal of the
    email-wide slowdown from the lock on one address.
    """

    attempt_id: int | None = None
    retry_after_seconds: int | None = None
    slowed_down: bool = False

    def __post_init__(self) -> None:
        if self.retry_after_seconds is not None and self.retry_after_seconds < 1:
            raise ValueError(f"LoginAttemptDecision.retry_after_seconds must be >= 1; got {self.retry_after_seconds}")
        if (self.attempt_id is None) == (self.retry_after_seconds is None):
            raise ValueError("LoginAttemptDecision is either admitted with an attempt_id or refused with a wait")

    @property
    def refused(self) -> bool:
        return self.retry_after_seconds is not None


class LoginLockoutGateway(Protocol):
    """Throttles password attempts, per email and client address.

    Two limits apply. A short lock on one (email, address) pair, so a typo
    streak or a single guesser is stopped without letting anyone else lock the
    account. And a slowdown per email across every address, so spreading the
    guesses over many addresses does not get around the first one. The
    slowdown spares an address that recently signed in to the account, so a
    flood of guesses from elsewhere does not keep its holder out.

    Time is passed in by the caller (typically via the shared-kernel ``TimeGateway``)
    so this gateway never reads the clock itself.
    """

    def register_attempt(self, emails: Sequence[str], client_ip: str, now: datetime) -> LoginAttemptDecision:
        """Decide on one attempt covering these emails and, unless refused, count it as a failure for each.

        Checking and counting are one atomic step: concurrent attempts cannot
        all pass the check before the first failure is recorded. The attempt
        is refused as soon as one email refuses it, and is then counted for
        none, so retrying early never extends the wait.
        """
        ...

    def record_successful_login(self, attempt_id: int) -> None:
        """The password of this admitted attempt proved right.

        Clears its address's count for each of its emails, takes the attempt
        back from the email-wide slowdown and remembers the address as one the
        holder signs in from.
        """
        ...

    def record_failed_login(self, attempt_id: int) -> tuple[str, ...]:
        """The password of this admitted attempt proved wrong.

        Returns the emails, normalized, whose slowdown this failure is the
        first to confirm in the episode: their holders are to be told. Only
        the wrong passwords reported here count towards that confirmation.
        """
        ...

    def record_unchecked_attempt(self, attempt_id: int) -> None:
        """The password of this admitted attempt could not be checked, for a reason other than the password.

        The attempt stays counted against both limits, but not as a wrong
        password: it never confirms a slowdown.
        """
        ...
