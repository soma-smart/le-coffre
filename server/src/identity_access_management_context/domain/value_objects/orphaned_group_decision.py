from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class HandOverGroup:
    """Give the group to another user, who becomes its owner."""

    new_owner_id: UUID


@dataclass(frozen=True)
class DeleteOrphanedGroup:
    """Delete the group along with the passwords it owns."""


OrphanedGroupDecision = HandOverGroup | DeleteOrphanedGroup
