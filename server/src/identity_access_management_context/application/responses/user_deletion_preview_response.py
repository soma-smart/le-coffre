from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class OrphanedGroupPreview:
    id: UUID
    name: str
    owned_password_count: int
    shared_password_count: int


@dataclass(frozen=True)
class UserDeletionPreviewResponse:
    personal_password_count: int
    groups: list[OrphanedGroupPreview]
    """The groups the user is the only owner of and that still hold passwords."""
