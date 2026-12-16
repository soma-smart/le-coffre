from dataclasses import dataclass
from datetime import datetime, timedelta

from identity_access_management_context.domain.exceptions import InvalidTokenInactivityLimitError


@dataclass(frozen=True)
class ServiceAccountTokenInactivity:
    """How long a service account's token may go unused before it stops working.

    One limit for every service account, read when the token is presented: a
    change applies to tokens already issued. A token's clock starts at its
    issuance and moves with each use.
    """

    max_idle: timedelta | None
    """Forever, if None."""

    @classmethod
    def from_seconds(cls, seconds: int) -> "ServiceAccountTokenInactivity":
        """Build the limit from a setting, where 0 turns it off."""
        if seconds < 0:
            raise InvalidTokenInactivityLimitError(seconds)
        return cls(max_idle=timedelta(seconds=seconds) if seconds else None)

    def deadline(self, last_used_at: datetime | None, issued_at: datetime | None) -> datetime | None:
        """When a token stops working unless used before, counted from its last use or else its issuance.

        None if it never will, and also if neither date is known: such a token is already idle.
        """
        clock_start = last_used_at or issued_at
        if self.max_idle is None or clock_start is None:
            return None
        return clock_start + self.max_idle

    def is_idle(self, last_used_at: datetime | None, issued_at: datetime | None, now: datetime) -> bool:
        if self.max_idle is None:
            return False
        deadline = self.deadline(last_used_at, issued_at)
        # Undated: nothing shows the token is recent, and renewing it gives a dated one.
        return deadline is None or now >= deadline
