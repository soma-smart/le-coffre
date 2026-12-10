from collections.abc import Sequence
from typing import Any
from uuid import UUID

from identity_access_management_context.application.gateways import (
    ServiceAccountEventRepository,
    ServiceAccountLifecycleFacts,
)
from identity_access_management_context.domain.events import (
    ServiceAccountCreatedEvent,
    ServiceAccountTokenRotatedEvent,
)
from identity_access_management_context.domain.events.service_account import (
    ServiceAccountEvent,
    ServiceAccountItemEvent,
)


class FakeServiceAccountEventRepository(ServiceAccountEventRepository):
    """In-memory service account event repository for testing.

    Folds its own appended events like the SQL adapter folds IamEvent rows, so the
    tests exercise the real derivation rather than a lookup table.
    """

    def __init__(self):
        self.events: list[dict[str, Any]] = []

    def extend(self, events: Sequence[ServiceAccountEvent]) -> None:
        for event in events:
            self.events.append(
                {
                    "event_id": event.event_id,
                    "event_type": event.event_type,
                    "occurred_on": event.occurred_on,
                    "actor_principal_id": event.actor_principal_id,
                    "event_data": event.event_data,
                    # Only item events name an account; a listing is group-scoped.
                    "service_account_id": (
                        event.service_account_id if isinstance(event, ServiceAccountItemEvent) else None
                    ),
                    "is_creation": isinstance(event, ServiceAccountCreatedEvent),
                    "is_rotation": isinstance(event, ServiceAccountTokenRotatedEvent),
                }
            )

    def get_lifecycle_facts(self, service_account_ids: Sequence[UUID]) -> Sequence[ServiceAccountLifecycleFacts]:
        # One slot per requested id, empty where no event was found.
        by_account = {event["service_account_id"]: event for event in self.events if event["is_creation"]}
        facts = []
        for account_id in service_account_ids:
            event = by_account.get(account_id)
            rotations = [e for e in self.events if e["is_rotation"] and e["service_account_id"] == account_id]
            last_rotation = max(rotations, key=lambda e: e["occurred_on"], default=None)
            created_by = event["actor_principal_id"] if event else None
            facts.append(
                ServiceAccountLifecycleFacts(
                    created_at=event["occurred_on"] if event else None,
                    created_by_principal_id=created_by,
                    last_rotated_at=last_rotation["occurred_on"] if last_rotation else None,
                    token_issued_by_principal_id=last_rotation["actor_principal_id"] if last_rotation else created_by,
                )
            )
        return facts
