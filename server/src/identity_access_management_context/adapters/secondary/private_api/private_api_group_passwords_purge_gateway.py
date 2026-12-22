from uuid import UUID

from identity_access_management_context.application.gateways import GroupPasswordsPurgeGateway
from password_management_context.adapters.primary.private_api import GroupPasswordsPurgeApi


class PrivateApiGroupPasswordsPurgeGateway(GroupPasswordsPurgeGateway):
    """Wraps password management's GroupPasswordsPurgeApi for groups about to be deleted"""

    def __init__(self, group_passwords_purge_api: GroupPasswordsPurgeApi):
        self._group_passwords_purge_api = group_passwords_purge_api

    def purge_group_passwords(self, group_id: UUID, deleted_by_principal_id: UUID) -> int:
        return self._group_passwords_purge_api.purge(group_id, deleted_by_principal_id)
