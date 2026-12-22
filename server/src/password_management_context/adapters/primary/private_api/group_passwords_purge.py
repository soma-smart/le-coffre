from uuid import UUID

from password_management_context.application.commands import PurgeGroupPasswordsCommand
from password_management_context.application.use_cases import PurgeGroupPasswordsUseCase


class GroupPasswordsPurgeApi:
    """Lets another context delete the passwords of a group it is about to delete."""

    def __init__(self, purge_group_passwords_use_case: PurgeGroupPasswordsUseCase):
        self._purge_group_passwords_use_case = purge_group_passwords_use_case

    def purge(self, group_id: UUID, deleted_by_principal_id: UUID) -> int:
        """Delete the passwords this group owns, with their shares and one-time links. Returns how many."""
        return self._purge_group_passwords_use_case.execute(
            PurgeGroupPasswordsCommand(group_id=group_id, deleted_by_principal_id=deleted_by_principal_id)
        )
