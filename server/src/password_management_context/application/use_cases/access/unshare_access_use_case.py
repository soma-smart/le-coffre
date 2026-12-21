import logging

from password_management_context.application.commands import UnshareResourceCommand
from password_management_context.application.gateways import (
    GroupAccessGateway,
    PasswordEventRepository,
    PasswordPermissionsRepository,
    PasswordRepository,
)
from password_management_context.application.services import (
    PasswordEventStorageService,
)
from password_management_context.domain.events import (
    PasswordUnsharedEvent,
)
from password_management_context.domain.exceptions import (
    CannotUnshareWithOwnerError,
    GroupNotFoundError,
    PasswordAccessDeniedError,
    PasswordNotFoundError,
    UserNotOwnerOfGroupError,
)
from shared_kernel.application.gateways import DomainEventPublisher
from shared_kernel.application.tracing import TracedUseCase

logger = logging.getLogger(__name__)


class UnshareAccessUseCase(TracedUseCase):
    """Withdraws a share, at the request of the password's owners or of the receiving group's."""

    def __init__(
        self,
        password_repository: PasswordRepository,
        password_permissions_repository: PasswordPermissionsRepository,
        group_access_gateway: GroupAccessGateway,
        event_publisher: DomainEventPublisher,
        password_event_repository: PasswordEventRepository,
    ):
        self.password_repository = password_repository
        self.password_permissions_repository = password_permissions_repository
        self.group_access_gateway = group_access_gateway
        self.event_publisher = event_publisher
        self.password_event_repository = password_event_repository

    def execute(self, command: UnshareResourceCommand):
        # Verify the password exists
        if not self.password_repository.get_by_id(command.password_id):
            raise PasswordNotFoundError(command.password_id)

        # Verify the target group exists
        if not self.group_access_gateway.group_exists(command.group_id):
            raise GroupNotFoundError(command.group_id)

        # Get the owner group of the password
        all_permissions = self.password_permissions_repository.list_all_permissions_for(command.password_id)

        # Find the owner group
        owner_group_id = None
        for entity_id, access in all_permissions.items():
            if access.is_owner:
                owner_group_id = entity_id
                break

        if not owner_group_id:
            raise PasswordAccessDeniedError(command.owner_id, command.password_id)

        # The password's owners may withdraw any share; an owner of the receiving
        # group may drop the one that reached it, since it was never asked for.
        if not (
            self.group_access_gateway.is_principal_owner_of_group(command.owner_id, owner_group_id)
            or (
                command.group_id in all_permissions
                and self.group_access_gateway.is_principal_owner_of_group(command.owner_id, command.group_id)
            )
        ):
            raise UserNotOwnerOfGroupError(command.owner_id, owner_group_id)

        # Cannot unshare with the owner group
        if command.group_id == owner_group_id:
            raise CannotUnshareWithOwnerError(command.group_id, command.password_id)

        # Revoke all access from the target group
        self.password_permissions_repository.revoke_access(command.group_id, command.password_id)

        logger.info(
            "Password share revoked",
            extra={
                "password_id": str(command.password_id),
                "unshared_with_group_id": str(command.group_id),
                "revoked_by": str(command.owner_id),
            },
        )

        # Store domain event
        event = PasswordUnsharedEvent(
            password_id=command.password_id,
            owner_group_id=owner_group_id,
            unshared_with_group_id=command.group_id,
            unshared_by_principal_id=command.owner_id,
        )
        event_storage_service = PasswordEventStorageService(self.password_event_repository)
        event_storage_service.store_event(event)
