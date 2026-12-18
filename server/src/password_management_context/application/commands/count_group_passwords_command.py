from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class CountGroupPasswordsCommand:
    group_id: UUID
