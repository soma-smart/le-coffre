from uuid import UUID

from password_management_context.application.commands import CountGroupPasswordsCommand
from password_management_context.application.use_cases import CountGroupPasswordsUseCase


class GroupPasswordCountApi:
    """Lets another context tell how many passwords a group owns and receives."""

    def __init__(self, count_group_passwords_use_case: CountGroupPasswordsUseCase):
        self._count_group_passwords_use_case = count_group_passwords_use_case

    def count(self, group_id: UUID) -> tuple[int, int]:
        """Return (owned, shared with it)."""
        counts = self._count_group_passwords_use_case.execute(CountGroupPasswordsCommand(group_id=group_id))
        return counts.owned, counts.shared
