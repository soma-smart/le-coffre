from password_management_context.application.commands import CountGroupPasswordsCommand
from password_management_context.application.gateways import PasswordPermissionsRepository
from password_management_context.application.responses import GroupPasswordCounts
from shared_kernel.application.tracing import TracedUseCase


class CountGroupPasswordsUseCase(TracedUseCase):
    """Counts the passwords a group owns and those shared with it, to tell what deleting the group removes."""

    def __init__(self, password_permissions_repository: PasswordPermissionsRepository):
        self.password_permissions_repository = password_permissions_repository

    def execute(self, command: CountGroupPasswordsCommand) -> GroupPasswordCounts:
        return GroupPasswordCounts(
            owned=len(self.password_permissions_repository.list_password_ids_owned_by(command.group_id)),
            shared=len(self.password_permissions_repository.list_password_ids_shared_with(command.group_id)),
        )
