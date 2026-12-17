from uuid import UUID

from password_management_context.application.commands import (
    ListPasswordEventsCommand,
)
from password_management_context.application.gateways import (
    GroupAccessGateway,
    PasswordEventRepository,
    PasswordPermissionsRepository,
    PasswordRepository,
    PasswordVaultAccessGateway,
    UserInfoGateway,
)
from password_management_context.application.gateways.password_permissions_repository import GroupPermissions
from password_management_context.application.responses import (
    EventActor,
    ListPasswordEventsResponse,
    PasswordEventItem,
)
from password_management_context.domain.exceptions import (
    PasswordAccessDeniedError,
    PasswordNotFoundError,
)
from shared_kernel.application.gateways.time_gateway import TimeGateway
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.services import AdminPermissionChecker

# The events that name the group a share was granted to, or withdrawn from.
_SHARE_GROUP_KEYS = ("shared_with_group_id", "unshared_with_group_id")


class ListPasswordEventsUseCase(TracedUseCase):
    """The history of a password.

    An administrator and the owner group see all of it. A recipient of a share
    sees the shares of its own groups and its own actions: not who else read
    the password, nor what was shared elsewhere.
    """

    def __init__(
        self,
        password_repository: PasswordRepository,
        password_permissions_repository: PasswordPermissionsRepository,
        group_access_gateway: GroupAccessGateway,
        password_event_repository: PasswordEventRepository,
        password_vault_access_gateway: PasswordVaultAccessGateway,
        user_info_gateway: UserInfoGateway,
        time_gateway: TimeGateway,
    ):
        self.password_repository = password_repository
        self.password_permissions_repository = password_permissions_repository
        self.group_access_gateway = group_access_gateway
        self.password_event_repository = password_event_repository
        self.password_vault_access_gateway = password_vault_access_gateway
        self.user_info_gateway = user_info_gateway
        self.time_gateway = time_gateway

    def execute(self, command: ListPasswordEventsCommand) -> ListPasswordEventsResponse:
        password_entity = self.password_repository.get_by_id(command.password_id)
        if not password_entity:
            raise PasswordNotFoundError(command.password_id)

        requester_id = command.requesting_user.user_id
        all_permissions = self.password_permissions_repository.list_all_permissions_for(command.password_id)
        is_admin = AdminPermissionChecker.is_admin(command.requesting_user)
        if not is_admin and not self._principal_has_access_through_groups(requester_id, all_permissions):
            raise PasswordAccessDeniedError(requester_id, command.password_id)

        self.password_vault_access_gateway.ensure_vault_is_unlocked()

        events = self.password_event_repository.list_events(
            password_id=command.password_id,
            event_types=command.event_types,
            start_date=command.start_date,
            end_date=command.end_date,
        )

        owner_group_id = next((group_id for group_id, access in all_permissions.items() if access.is_owner), None)
        if not is_admin and not (owner_group_id is not None and self._belongs_to(requester_id, owner_group_id)):
            events = self._concerning(requester_id, events)

        actors: dict[UUID, EventActor | None] = {}

        def actor_of(principal_id: UUID) -> EventActor | None:
            # A history repeats the same few actors: each is looked up once.
            if principal_id not in actors:
                info = self.user_info_gateway.get_principal(principal_id)
                actors[principal_id] = (
                    None if info is None else EventActor(kind=info.kind, display_name=info.display_name)
                )
            return actors[principal_id]

        event_items = []
        for event in events:
            enriched_event_data = dict(event["event_data"])

            if event["event_type"] == "PasswordSharedEvent" and "shared_with_group_id" in enriched_event_data:
                group_id_str = enriched_event_data["shared_with_group_id"]
                if group_id_str:
                    group_name = self.user_info_gateway.get_group_name(UUID(group_id_str))
                    if group_name:
                        enriched_event_data["shared_with_group_name"] = group_name

            if event["event_type"] == "PasswordUnsharedEvent" and "unshared_with_group_id" in enriched_event_data:
                group_id_str = enriched_event_data["unshared_with_group_id"]
                if group_id_str:
                    group_name = self.user_info_gateway.get_group_name(UUID(group_id_str))
                    if group_name:
                        enriched_event_data["unshared_with_group_name"] = group_name

            event_items.append(
                PasswordEventItem(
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

        return ListPasswordEventsResponse(events=event_items)

    def _concerning(self, principal_id: UUID, events: list[dict]) -> list[dict]:
        """The events this principal took part in, or that shared the password with one of its groups."""
        belongs: dict[str, bool] = {}

        def in_its_group(group_id: str) -> bool:
            if group_id not in belongs:
                belongs[group_id] = self._belongs_to(principal_id, UUID(group_id))
            return belongs[group_id]

        return [
            event
            for event in events
            if str(event["actor_principal_id"]) == str(principal_id)
            or any(
                isinstance(event["event_data"].get(key), str) and in_its_group(event["event_data"][key])
                for key in _SHARE_GROUP_KEYS
            )
        ]

    def _principal_has_access_through_groups(self, principal_id: UUID, all_permissions: GroupPermissions) -> bool:
        now = self.time_gateway.get_current_time()

        for group_id, access in all_permissions.items():
            # The history names who reached the password and when it was shared,
            # so it has to lapse with the access it documents. Keeping it open
            # once the share expired would make the revocation only partial.
            if access.grants_read(now) and self._belongs_to(principal_id, group_id):
                return True

        return False

    def _belongs_to(self, principal_id: UUID, group_id: UUID) -> bool:
        return self.group_access_gateway.is_principal_owner_of_group(
            principal_id, group_id
        ) or self.group_access_gateway.is_principal_member_of_group(principal_id, group_id)
