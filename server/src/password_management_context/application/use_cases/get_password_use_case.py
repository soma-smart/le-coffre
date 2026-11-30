import logging
from uuid import UUID

from password_management_context.application.commands import GetPasswordCommand
from password_management_context.application.gateways import (
    GroupAccessGateway,
    PasswordEncryptionGateway,
    PasswordEventRepository,
    PasswordPermissionsRepository,
    PasswordRepository,
)
from password_management_context.application.responses import PasswordFieldsResponse
from password_management_context.application.services import PasswordEventStorageService
from password_management_context.domain.entities import Password
from password_management_context.domain.events import (
    PasswordAccessedEvent,
)
from password_management_context.domain.exceptions import (
    PasswordAccessDeniedError,
    PasswordNotFoundError,
)
from password_management_context.domain.value_objects import PasswordField
from shared_kernel.application.gateways import DomainEventPublisher
from shared_kernel.application.gateways.time_gateway import TimeGateway
from shared_kernel.application.tracing import TracedUseCase

logger = logging.getLogger(__name__)


class GetPasswordUseCase(TracedUseCase):
    def __init__(
        self,
        password_repository: PasswordRepository,
        password_encryption_gateway: PasswordEncryptionGateway,
        password_permissions_repository: PasswordPermissionsRepository,
        group_access_gateway: GroupAccessGateway,
        event_publisher: DomainEventPublisher,
        password_event_repository: PasswordEventRepository,
        time_gateway: TimeGateway,
    ):
        self.password_repository = password_repository
        self.password_encryption_gateway = password_encryption_gateway
        self.password_permissions_repository = password_permissions_repository
        self.group_access_gateway = group_access_gateway
        self.event_publisher = event_publisher
        self.password_event_repository = password_event_repository
        self.time_gateway = time_gateway

    def execute(self, command: GetPasswordCommand) -> PasswordFieldsResponse:
        """Every read is recorded as an access, whatever fields it asked for."""
        password_entity = self.password_repository.get_by_id(command.password_id)
        if not password_entity:
            raise PasswordNotFoundError(command.password_id)

        # Check if the requester has access through its groups
        if not self._principal_has_access_through_groups(command.requester_id, command.password_id):
            raise PasswordAccessDeniedError(command.requester_id, command.password_id)

        logger.info("Password accessed")
        read = self._read(password_entity, command.fields)

        event = PasswordAccessedEvent(
            password_id=password_entity.id,
            password_name=password_entity.name,
            accessed_by_principal_id=command.requester_id,
            credential_id=command.credential_id,
        )
        event_storage_service = PasswordEventStorageService(self.password_event_repository)
        event_storage_service.store_event(event)

        return PasswordFieldsResponse(values=read)

    def _read(self, password: Password, fields: frozenset[PasswordField]) -> dict[PasswordField, str | None]:
        read: dict[PasswordField, str | None] = {}
        if PasswordField.NAME in fields:
            read[PasswordField.NAME] = password.name
        if PasswordField.LOGIN in fields:
            read[PasswordField.LOGIN] = password.login
        if PasswordField.URL in fields:
            read[PasswordField.URL] = password.url
        if PasswordField.PASSWORD in fields:
            read[PasswordField.PASSWORD] = self.password_encryption_gateway.decrypt(password.encrypted_value)
        return read

    def _principal_has_access_through_groups(self, principal_id: UUID, password_id: UUID) -> bool:
        """Check if a principal has access to the password through any of its groups"""
        all_permissions = self.password_permissions_repository.list_all_permissions_for(password_id)
        now = self.time_gateway.get_current_time()

        for group_id, access in all_permissions.items():
            # An expired share is indistinguishable from no share at all here:
            # grants_read folds the deadline into the permission check.
            if not access.grants_read(now):
                continue

            is_owner = self.group_access_gateway.is_principal_owner_of_group(principal_id, group_id)
            is_member = self.group_access_gateway.is_principal_member_of_group(principal_id, group_id)

            if is_owner or is_member:
                return True

        return False
