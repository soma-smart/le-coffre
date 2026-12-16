from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class NotifyServiceAccountIssuerLeftCommand:
    group_name: str
    departed_user_name: str
    service_account_names: Sequence[str]
    remaining_owner_ids: Sequence[UUID]
