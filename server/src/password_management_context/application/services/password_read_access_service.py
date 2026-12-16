"""Service resolving who can read a password"""

from collections.abc import Iterable
from datetime import datetime
from uuid import UUID

from password_management_context.application.gateways import (
    GroupAccessGateway,
    PasswordPermissionsRepository,
)
from password_management_context.domain.value_objects import PasswordGroupAccess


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
        return self._reads_through_any(principal_id, all_permissions, now, {})

    def readable_among(self, principal_id: UUID, password_ids: Iterable[UUID], now: datetime) -> set[UUID]:
        """The passwords of the batch this principal can read: one permissions query, one lookup per group."""
        permissions = self.password_permissions_repository.list_all_permissions_for_bulk(list(set(password_ids)))
        belongs: dict[UUID, bool] = {}
        return {
            password_id
            for password_id, group_permissions in permissions.items()
            if self._reads_through_any(principal_id, group_permissions, now, belongs)
        }

    def _reads_through_any(
        self,
        principal_id: UUID,
        group_permissions: dict[UUID, PasswordGroupAccess],
        now: datetime,
        belongs: dict[UUID, bool],
    ) -> bool:
        for group_id, access in group_permissions.items():
            if not access.grants_read(now):
                continue
            if group_id not in belongs:
                belongs[group_id] = self._belongs_to(principal_id, group_id)
            if belongs[group_id]:
                return True
        return False

    def _belongs_to(self, principal_id: UUID, group_id: UUID) -> bool:
        return self.group_access_gateway.is_principal_owner_of_group(
            principal_id, group_id
        ) or self.group_access_gateway.is_principal_member_of_group(principal_id, group_id)
