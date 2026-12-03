from uuid import UUID

from identity_access_management_context.application.commands import (
    ListGroupEventsCommand,
)
from identity_access_management_context.application.gateways import (
    GroupEventRepository,
    GroupMemberRepository,
    GroupRepository,
    UserRepository,
)
from identity_access_management_context.application.responses import (
    GetPrincipalResponse,
    GroupEventItem,
    ListGroupEventsResponse,
)
from identity_access_management_context.domain.exceptions import (
    GroupNotFoundException,
    UserNotOwnerOfGroupException,
)
from shared_kernel.application.gateways import PrincipalRepository
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.services import AdminPermissionChecker


class ListGroupEventsUseCase(TracedUseCase):
    def __init__(
        self,
        group_repository: GroupRepository,
        group_member_repository: GroupMemberRepository,
        user_repository: UserRepository,
        group_event_repository: GroupEventRepository,
        principal_repository: PrincipalRepository,
    ):
        self.group_repository = group_repository
        self.group_member_repository = group_member_repository
        self.user_repository = user_repository
        self.group_event_repository = group_event_repository
        self.principal_repository = principal_repository

    def execute(self, command: ListGroupEventsCommand) -> ListGroupEventsResponse:
        group = self.group_repository.get_by_id(command.group_id)
        if group is None:
            raise GroupNotFoundException(command.group_id)

        if not AdminPermissionChecker.is_admin(command.requesting_user):
            if not self.group_member_repository.is_owner(command.group_id, command.requesting_user.user_id):
                raise UserNotOwnerOfGroupException(command.requesting_user.user_id, command.group_id)

        events = self.group_event_repository.list_events(
            group_id=command.group_id,
            event_types=command.event_types,
            start_date=command.start_date,
            end_date=command.end_date,
        )

        actors: dict[UUID, GetPrincipalResponse | None] = {}
        member_emails: dict[UUID, str | None] = {}

        def actor_of(principal_id: UUID) -> GetPrincipalResponse | None:
            if principal_id not in actors:
                actor = self.principal_repository.get_by_id(principal_id)
                actors[principal_id] = GetPrincipalResponse.of(actor) if actor else None
            return actors[principal_id]

        def email_of(user_id: UUID) -> str | None:
            if user_id not in member_emails:
                user = self.user_repository.get_by_id(user_id)
                member_emails[user_id] = user.email if user else None
            return member_emails[user_id]

        event_items = []
        for event in events:
            enriched_event_data = dict(event["event_data"])

            member_id = enriched_event_data.get("user_id")
            if member_id:
                member_email = email_of(UUID(member_id))
                if member_email:
                    enriched_event_data["user_email"] = member_email

            event_items.append(
                GroupEventItem(
                    event_id=str(event["event_id"]),
                    event_type=event["event_type"],
                    occurred_on=event["occurred_on"].isoformat()
                    if hasattr(event["occurred_on"], "isoformat")
                    else event["occurred_on"],
                    actor_principal_id=str(event["actor_principal_id"]),
                    actor=actor_of(UUID(str(event["actor_principal_id"]))),
                    event_data=enriched_event_data,
                )
            )

        return ListGroupEventsResponse(events=event_items)
