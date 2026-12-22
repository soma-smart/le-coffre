from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from identity_access_management_context.domain.exceptions import (
    ExtensionPairingAlreadyResolvedError,
    ExtensionPairingDeniedError,
    ExtensionPairingExpiredError,
    ExtensionPairingFromAnotherAddressError,
    ExtensionPairingNotApprovedError,
    InvalidPkceVerifierError,
)
from identity_access_management_context.domain.value_objects.pairing_user_code import (
    PairingUserCode,
)
from identity_access_management_context.domain.value_objects.pkce_challenge import (
    PkceChallenge,
    PkceVerifier,
)

# Each active token is an independent, long-lived read grant living in a browser
# profile. Capping how many can exist at once bounds that exposure and makes an
# accidental burst of pairings visible. Revoked, expired and idle tokens free
# their slot, so this never blocks someone who re-pairs over time.
MAX_ACTIVE_TOKENS_PER_USER = 5

# A pairing approved from another address than the one that started it is
# either a script on a remote machine or someone else's request: its token
# expires soon, so a mistaken approval does not grant the full lifetime.
OTHER_ADDRESS_TOKEN_LIFETIME = timedelta(hours=24)


def other_address_token_lifetime(configured: timedelta) -> timedelta:
    return min(configured, OTHER_ADDRESS_TOKEN_LIFETIME)


@dataclass
class ExtensionPairing:
    """An in-flight request to connect one browser extension to one account.

    Deliberately a separate entity from the token credential record it ends in,
    rather than a "pending" state on it: a pending or denied pairing must never
    occupy a credential row, so that "a token credential record exists" always
    means "a credential was actually issued". Any future code that reads existence as
    validity is then correct by construction.

    Rows are not an audit trail: every start purges whatever has expired,
    resolved or not, since a pairing is only ever read by its code during its
    ten-minute life. The durable record of a pairing is the ExtensionPairedEvent
    the exchange appends to the admin event log.
    """

    id: UUID
    user_code: PairingUserCode
    code_challenge: PkceChallenge
    device_name: str
    created_at: datetime
    expires_at: datetime
    approved_at: datetime | None = None
    approved_by_user_id: UUID | None = None
    denied_at: datetime | None = None
    consumed_at: datetime | None = None
    created_from_ip: str | None = None
    # The address compared with the approver's, None when it cannot tell this client apart.
    created_from_comparable_ip: str | None = None
    approved_from_ip: str | None = None
    other_address_confirmed: bool = False

    @classmethod
    def create(
        cls,
        user_code: PairingUserCode,
        code_challenge: PkceChallenge,
        device_name: str,
        lifetime: timedelta,
        now: datetime,
        created_from_ip: str | None = None,
        created_from_comparable_ip: str | None = None,
    ) -> "ExtensionPairing":
        return cls(
            id=uuid4(),
            user_code=user_code,
            code_challenge=code_challenge,
            device_name=device_name,
            created_at=now,
            expires_at=now + lifetime,
            created_from_ip=created_from_ip,
            created_from_comparable_ip=created_from_comparable_ip,
        )

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def is_resolved(self) -> bool:
        return self.approved_at is not None or self.denied_at is not None

    def is_consumed(self) -> bool:
        return self.consumed_at is not None

    def ensure_resolvable(self, now: datetime) -> None:
        """Raise unless this pairing can still be approved or denied."""
        if self.is_resolved() or self.is_consumed():
            raise ExtensionPairingAlreadyResolvedError()
        if self.is_expired(now):
            raise ExtensionPairingExpiredError()

    def comes_from(self, ip: str | None) -> bool:
        """Whether this pairing was started from `ip`. An unknown address never matches."""
        return self.created_from_comparable_ip is not None and ip is not None and self.created_from_comparable_ip == ip

    def approve(
        self, user_id: UUID, now: datetime, approved_from_ip: str | None, other_address_confirmed: bool = False
    ) -> None:
        self.ensure_resolvable(now)
        if not self.comes_from(approved_from_ip) and not other_address_confirmed:
            raise ExtensionPairingFromAnotherAddressError()
        self.approved_at = now
        self.approved_by_user_id = user_id
        self.approved_from_ip = approved_from_ip
        self.other_address_confirmed = other_address_confirmed

    def token_lifetime(
        self, configured: timedelta, approved_from_ip: str | None, other_address_confirmed: bool = False
    ) -> timedelta:
        """The lifetime of the token this pairing mints once approved from `approved_from_ip`.

        A confirmation shortens it even from the same address: the page showed a day when it was given.
        """
        if self.comes_from(approved_from_ip) and not other_address_confirmed:
            return configured
        return other_address_token_lifetime(configured)

    def deny(self, now: datetime) -> None:
        self.ensure_resolvable(now)
        self.denied_at = now

    def ensure_exchangeable(self, verifier: PkceVerifier, now: datetime) -> UUID:
        """Validate an exchange attempt and return the approving user's id.

        Order matters. The verifier is checked *first*, before expiry, approval
        or denial: every other outcome is only disclosed to a caller who has
        already proved it owns this pairing. That is what makes it safe for the
        exchange endpoint to distinguish "still pending" from "gone", the
        distinction is not an oracle for anyone else.
        """
        if not self.code_challenge.matches(verifier):
            raise InvalidPkceVerifierError()
        if self.is_consumed():
            raise ExtensionPairingAlreadyResolvedError()
        if self.denied_at is not None:
            raise ExtensionPairingDeniedError()
        if self.is_expired(now):
            raise ExtensionPairingExpiredError()
        if self.approved_at is None or self.approved_by_user_id is None:
            raise ExtensionPairingNotApprovedError()
        return self.approved_by_user_id

    def mark_consumed(self, now: datetime) -> None:
        self.consumed_at = now
