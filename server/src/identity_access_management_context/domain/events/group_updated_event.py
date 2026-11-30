from datetime import UTC, datetime
from uuid import UUID, uuid4

from shared_kernel.domain.entities import DomainEvent
from shared_kernel.domain.value_objects import EventPriority


class GroupUpdatedEvent(DomainEvent):
    def __init__(
        self,
        group_id: UUID,
        new_name: str,
        updated_by_principal_id: UUID,
        event_id: UUID | None = None,
        occurred_on: datetime | None = None,
    ):
        super().__init__(
            event_id=event_id or uuid4(),
            occurred_on=occurred_on or datetime.now(UTC),
            priority=EventPriority.MEDIUM,
        )
        self.group_id = group_id
        self.new_name = new_name
        self.updated_by_principal_id = updated_by_principal_id
