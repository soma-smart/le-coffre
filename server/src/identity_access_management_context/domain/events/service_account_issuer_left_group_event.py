from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shared_kernel.domain.entities import DomainEvent
from shared_kernel.domain.value_objects import EventPriority


class ServiceAccountIssuerLeftGroupEvent(DomainEvent):
    """Someone left a group while still the issuer of some of its active service account tokens.

    Carries the names, since the departed user's row may be deleted right after.
    """

    def __init__(
        self,
        group_id: UUID,
        group_name: str,
        departed_user_id: UUID,
        departed_user_name: str,
        service_account_names: Sequence[str],
        remaining_owner_ids: Sequence[UUID],
        event_id: UUID | None = None,
        occurred_on: datetime | None = None,
    ):
        super().__init__(
            event_id=event_id or uuid4(),
            occurred_on=occurred_on or datetime.now(UTC),
            priority=EventPriority.HIGH,
        )
        self.group_id = group_id
        self.group_name = group_name
        self.departed_user_id = departed_user_id
        self.departed_user_name = departed_user_name
        self.service_account_names = tuple(service_account_names)
        self.remaining_owner_ids = tuple(remaining_owner_ids)
