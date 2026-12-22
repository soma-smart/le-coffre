from typing import NamedTuple, Protocol
from uuid import UUID


class GroupPasswordCount(NamedTuple):
    owned: int
    shared: int


class GroupPasswordCountGateway(Protocol):
    def count_for_group(self, group_id: UUID) -> GroupPasswordCount:
        """How many passwords the group owns, and how many other groups shared with it."""
        ...
