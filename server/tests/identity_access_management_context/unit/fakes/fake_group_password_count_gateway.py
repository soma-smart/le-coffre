from uuid import UUID

from identity_access_management_context.application.gateways import GroupPasswordCount, GroupPasswordCountGateway


class FakeGroupPasswordCountGateway(GroupPasswordCountGateway):
    def __init__(self):
        self.counts: dict[UUID, GroupPasswordCount] = {}

    def count_for_group(self, group_id: UUID) -> GroupPasswordCount:
        return self.counts.get(group_id, GroupPasswordCount(owned=0, shared=0))

    def set_counts(self, group_id: UUID, owned: int, shared: int = 0) -> None:
        self.counts[group_id] = GroupPasswordCount(owned=owned, shared=shared)
