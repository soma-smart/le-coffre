from typing import Protocol
from uuid import UUID


class GroupPasswordsPurgeGateway(Protocol):
    def purge_group_passwords(self, group_id: UUID, deleted_by_principal_id: UUID) -> int:
        """Delete the passwords this group owns, with their shares and one-time links. Returns how many."""
        ...
