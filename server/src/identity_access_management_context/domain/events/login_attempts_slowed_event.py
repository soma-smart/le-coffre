from datetime import UTC, datetime
from uuid import UUID, uuid4

from shared_kernel.domain.entities import DomainEvent
from shared_kernel.domain.value_objects import EventPriority


class LoginAttemptsSlowedEvent(DomainEvent):
    """Failed password attempts on one email, spread over addresses, reached the slowdown threshold.

    Raised once per episode, so the holder of the address can be told without
    being sent an email per attempt.
    """

    def __init__(
        self,
        email: str,
        event_id: UUID | None = None,
        occurred_on: datetime | None = None,
    ):
        super().__init__(
            event_id=event_id or uuid4(),
            occurred_on=occurred_on or datetime.now(UTC),
            priority=EventPriority.HIGH,
        )
        self.email = email
