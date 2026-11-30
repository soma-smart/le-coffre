from datetime import UTC, datetime
from uuid import UUID, uuid4

from shared_kernel.domain.entities import DomainEvent
from shared_kernel.domain.value_objects import EventPriority


class UserCreatedEvent(DomainEvent):
    def __init__(
        self,
        user_id: UUID,
        username: str,
        email: str,
        created_by_principal_id: UUID,
        event_id: UUID | None = None,
        occurred_on: datetime | None = None,
    ):
        super().__init__(
            event_id=event_id or uuid4(),
            occurred_on=occurred_on or datetime.now(UTC),
            priority=EventPriority.HIGH,
        )
        self.user_id = user_id
        self.username = username
        self.email = email
        self.created_by_principal_id = created_by_principal_id
