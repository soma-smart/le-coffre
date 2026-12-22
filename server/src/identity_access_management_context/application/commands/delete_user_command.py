from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from identity_access_management_context.domain.value_objects import OrphanedGroupDecision
from shared_kernel.domain.entities import AuthenticatedUser


@dataclass
class DeleteUserCommand:
    requesting_user: AuthenticatedUser
    user_id: UUID
    group_decisions: Mapping[UUID, OrphanedGroupDecision] = field(default_factory=dict)
    """What happens to each group the user is the only owner of and that still holds passwords."""
