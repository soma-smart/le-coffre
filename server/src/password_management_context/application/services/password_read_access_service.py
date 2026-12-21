"""Service resolving who can read a password"""

from collections.abc import Collection, Iterable, Mapping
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
        return self.readable_by_principal({principal_id: set(password_ids)}, now)[principal_id]

    def readable_by_principal(
        self, password_ids_by_principal: Mapping[UUID, Collection[UUID]], now: datetime
    ) -> dict[UUID, set[UUID]]:
        """Same answer for several principals at once, still from a single permissions query."""
        all_ids = list({password_id for ids in password_ids_by_principal.values() for password_id in ids})
        permissions = self.password_permissions_repository.list_all_permissions_for_bulk(all_ids)
        readable: dict[UUID, set[UUID]] = {}
        for principal_id, password_ids in password_ids_by_principal.items():
            belongs: dict[UUID, bool] = {}
            readable[principal_id] = {
                password_id
                for password_id in password_ids
                if password_id in permissions
                and self._reads_through_any(principal_id, permissions[password_id], now, belongs)
            }
        return readable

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
