from dataclasses import dataclass
from uuid import UUID


@dataclass
class PurgeGroupPasswordsCommand:
    group_id: UUID
    deleted_by_principal_id: UUID
