from uuid import UUID

from identity_access_management_context.application.gateways import GroupPasswordsPurgeGateway


class FakeGroupPasswordsPurgeGateway(GroupPasswordsPurgeGateway):
    def __init__(self):
        self.purged: list[tuple[UUID, UUID]] = []
        self.failure: Exception | None = None

    def purge_group_passwords(self, group_id: UUID, deleted_by_principal_id: UUID) -> int:
        if self.failure is not None:
            raise self.failure
        self.purged.append((group_id, deleted_by_principal_id))
        return 0
