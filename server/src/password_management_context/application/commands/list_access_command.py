from dataclasses import dataclass
from uuid import UUID

from shared_kernel.domain.entities import AuthenticatedUser


@dataclass
class ListAccessCommand:
    requesting_user: AuthenticatedUser
    password_id: UUID
