from uuid import UUID

from identity_access_management_context.application.gateways import GroupPasswordCount, GroupPasswordCountGateway
from password_management_context.adapters.primary.private_api import GroupPasswordCountApi


class PrivateApiGroupPasswordCountGateway(GroupPasswordCountGateway):
    def __init__(self, group_password_count_api: GroupPasswordCountApi):
        self._group_password_count_api = group_password_count_api

    def count_for_group(self, group_id: UUID) -> GroupPasswordCount:
        owned, shared = self._group_password_count_api.count(group_id)
        return GroupPasswordCount(owned=owned, shared=shared)
