from password_management_context.application.commands import PurgeGroupPasswordsCommand
from password_management_context.application.gateways import (
    OneTimeLinkRepository,
    PasswordEventRepository,
    PasswordPermissionsRepository,
    PasswordRepository,
)
from password_management_context.application.services import PasswordEventStorageService
from password_management_context.domain.events import PasswordDeletedEvent
from shared_kernel.application.tracing import TracedUseCase


class PurgeGroupPasswordsUseCase(TracedUseCase):
    """Deletes the passwords a group owns, with their shares and one-time links, before the group goes.

    No permission check: the caller already decided the group goes, as when its
    account is deleted. Each step commits on its own, so the steps are ordered
    for a second run to finish what a failed one left.
    """

    def __init__(
        self,
        password_repository: PasswordRepository,
        password_permissions_repository: PasswordPermissionsRepository,
        one_time_link_repository: OneTimeLinkRepository,
        password_event_repository: PasswordEventRepository,
    ):
        self.password_repository = password_repository
        self.password_permissions_repository = password_permissions_repository
        self.one_time_link_repository = one_time_link_repository
        self.password_event_repository = password_event_repository

    def execute(self, command: PurgeGroupPasswordsCommand) -> int:
        """Return how many passwords were deleted."""
        # Read first: every deletion below goes through the ownership rows, removed last.
        password_ids = self.password_permissions_repository.list_password_ids_owned_by(command.group_id)

        for password_id in password_ids:
            self.one_time_link_repository.delete_for_password(password_id)
        self.password_repository.delete_by_owner_group(command.group_id)

        # Recorded while the ownership rows still name the passwords, so a second run records what a failed one missed.
        already_recorded = {
            str(event["password_id"])
            for event in self.password_event_repository.list_events_bulk(
                password_ids, event_types=[PasswordDeletedEvent.__name__]
            )
        }
        event_storage_service = PasswordEventStorageService(self.password_event_repository)
        for password_id in password_ids:
            if str(password_id) in already_recorded:
                continue
            event_storage_service.store_event(
                PasswordDeletedEvent(
                    password_id=password_id,
                    deleted_by_principal_id=command.deleted_by_principal_id,
                    owner_group_id=command.group_id,
                )
            )

        self.password_permissions_repository.revoke_all_access_for_owner_group(command.group_id)
        self.password_permissions_repository.revoke_all_access_held_by_group(command.group_id)
        return len(password_ids)
