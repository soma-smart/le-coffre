import logging

from password_management_context.application.commands import UpdatePasswordCommand
from password_management_context.application.gateways import (
    GroupAccessGateway,
    OneTimeLinkRepository,
    PasswordEncryptionGateway,
    PasswordEventRepository,
    PasswordPermissionsRepository,
    PasswordRepository,
)
from password_management_context.application.services import (
    PasswordEventStorageService,
)
from password_management_context.domain.events import (
    PasswordUpdatedEvent,
)
from password_management_context.domain.exceptions import (
    NotPasswordOwnerError,
    PasswordNotFoundError,
    UserNotOwnerOfGroupError,
)
from password_management_context.domain.value_objects import OneTimeLinkRevocationReason
from shared_kernel.application.gateways import DomainEventPublisher, TimeGateway
from shared_kernel.application.tracing import TracedUseCase

logger = logging.getLogger(__name__)


class UpdatePasswordUseCase(TracedUseCase):
    def __init__(
        self,
        password_repository: PasswordRepository,
        password_encryption_gateway: PasswordEncryptionGateway,
        password_permissions_repository: PasswordPermissionsRepository,
        group_access_gateway: GroupAccessGateway,
        event_publisher: DomainEventPublisher,
        password_event_repository: PasswordEventRepository,
        one_time_link_repository: OneTimeLinkRepository,
        time_gateway: TimeGateway,
    ):
        self.password_repository = password_repository
        self.password_encryption_gateway = password_encryption_gateway
        self.password_permissions_repository = password_permissions_repository
        self.group_access_gateway = group_access_gateway
        self.event_publisher = event_publisher
        self.password_event_repository = password_event_repository
        self.one_time_link_repository = one_time_link_repository
        self.time_gateway = time_gateway

    def execute(self, new_password: UpdatePasswordCommand) -> None:
        existing_password = self.password_repository.get_by_id(new_password.id)
        if not existing_password:
            raise PasswordNotFoundError(new_password.id)

        # Get the owner group of the password
        all_permissions = self.password_permissions_repository.list_all_permissions_for(new_password.id)

        # Find the owner group (there should be exactly one)
        owner_group_id = None
        for entity_id, access in all_permissions.items():
            if access.is_owner:
                owner_group_id = entity_id
                break

        if not owner_group_id:
            raise NotPasswordOwnerError(new_password.requester_id, new_password.id)

        # Check if the user owns the group that owns the password
        if not self.group_access_gateway.is_principal_owner_of_group(new_password.requester_id, owner_group_id):
            raise UserNotOwnerOfGroupError(new_password.requester_id, owner_group_id)

        # Track what changed
        has_name_changed = False
        has_password_changed = False
        has_folder_changed = False
        has_login_changed = False
        has_url_changed = False

        # Compared in clear: the cipher is salted, so the same value never
        # encrypts to the same text twice.
        if new_password.password and new_password.password != self.password_encryption_gateway.decrypt(
            existing_password.encrypted_value
        ):
            existing_password.encrypted_value = self.password_encryption_gateway.encrypt(new_password.password)
            has_password_changed = True

        if new_password.name != existing_password.name:
            existing_password.name = new_password.name
            has_name_changed = True

        previous_folder = existing_password.folder
        existing_password.folder = new_password.folder
        if existing_password.folder != previous_folder:
            has_folder_changed = True

        new_login = new_password.login or None
        if new_login != existing_password.login:
            existing_password.login = new_login
            has_login_changed = True

        new_url = new_password.url or None
        if new_url != existing_password.url:
            existing_password.url = new_url
            has_url_changed = True

        anything_changed = any(
            [
                has_name_changed,
                has_password_changed,
                has_folder_changed,
                has_login_changed,
                has_url_changed,
            ]
        )

        if not anything_changed:
            return

        one_time_links_kept = has_password_changed and new_password.keep_one_time_links
        if has_password_changed and not one_time_links_kept:
            self._revoke_links_to_previous_secret(existing_password.id)

        self.password_repository.update(existing_password)

        event = PasswordUpdatedEvent(
            password_id=existing_password.id,
            updated_by_principal_id=new_password.requester_id,
            has_name_changed=has_name_changed,
            has_password_changed=has_password_changed,
            has_folder_changed=has_folder_changed,
            has_login_changed=has_login_changed,
            has_url_changed=has_url_changed,
            one_time_links_kept=one_time_links_kept,
        )
        event_storage_service = PasswordEventStorageService(self.password_event_repository)
        event_storage_service.store_event(event)

    def _revoke_links_to_previous_secret(self, password_id) -> None:
        # Before the new value is written: should that write fail, the links are
        # already dead and the old secret is still in place, never the reverse.
        revoked = self.one_time_link_repository.revoke_active_for_password(
            password_id, self.time_gateway.get_current_time(), OneTimeLinkRevocationReason.SECRET_CHANGED
        )
        if revoked:
            logger.info(
                "One-time links revoked on secret change",
                extra={"password_id": str(password_id), "revoked_count": revoked},
            )
