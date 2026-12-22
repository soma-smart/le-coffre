from dataclasses import dataclass

from shared_kernel.domain.entities import ValidatedUser


@dataclass
class ApproveExtensionPairingCommand:
    user_code: str
    requesting_user: ValidatedUser
    approved_from_ip: str | None
    other_address_confirmed: bool = False
    """The approver said they started the pairing on another machine."""
