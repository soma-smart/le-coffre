"""Service resolving who can read a password"""

from datetime import datetime
from uuid import UUID

from password_management_context.application.gateways import (
    GroupAccessGateway,
    PasswordPermissionsRepository,
)


class PasswordReadAccessService:
    """Answers "can this principal read this password right now".

    Read access goes through a group: the owning group, or a group the password
    is shared with whose share has not expired. Same rule as GetPasswordUseCase.
    """

    def __init__(
        self,
        password_permissions_repository: PasswordPermissionsRepository,
        group_access_gateway: GroupAccessGateway,
    ):
        self.password_permissions_repository = password_permissions_repository
        self.group_access_gateway = group_access_gateway

    def can_read(self, principal_id: UUID, password_id: UUID, now: datetime) -> bool:
        all_permissions = self.password_permissions_repository.list_all_permissions_for(password_id)
        return any(
            access.grants_read(now) and self._belongs_to(principal_id, group_id)
            for group_id, access in all_permissions.items()
        )

    def _belongs_to(self, principal_id: UUID, group_id: UUID) -> bool:
        return self.group_access_gateway.is_principal_owner_of_group(
            principal_id, group_id
        ) or self.group_access_gateway.is_principal_member_of_group(principal_id, group_id)
