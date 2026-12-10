from dataclasses import dataclass, field

from identity_access_management_context.domain.value_objects.email_address import EmailAddress
from shared_kernel.domain.value_objects.credential import Credential


@dataclass(frozen=True)
class PasswordCredential(Credential):
    """An email and the password a user typed with it."""

    email: str
    password: str = field(repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "email", EmailAddress(self.email).value)
