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
# Filed under the link's issuer, but done by an anonymous reader: not an action of the issuer's.
_NOT_THE_ACTOR_S_OWN = frozenset({"OneTimeLinkReadEvent"})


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
        its_groups = set() if is_admin else self.group_access_gateway.groups_among(requester_id, all_permissions.keys())
        if not is_admin and not self._has_live_access(its_groups, all_permissions):
            raise PasswordAccessDeniedError(requester_id, command.password_id)

        self.password_vault_access_gateway.ensure_vault_is_unlocked()

        events = self.password_event_repository.list_events(
            password_id=command.password_id,
            event_types=command.event_types,
            start_date=command.start_date,
            end_date=command.end_date,
        )

        owner_group_id = next((group_id for group_id, access in all_permissions.items() if access.is_owner), None)
        if not is_admin and owner_group_id not in its_groups:
            events = self._concerning(requester_id, its_groups, events)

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

    def _concerning(self, principal_id: UUID, its_groups: set[UUID], events: list[dict]) -> list[dict]:
        """The events this principal took part in, or that shared the password with one of its groups."""

        def share_groups(event: dict) -> set[UUID]:
            return {UUID(value) for key in _SHARE_GROUP_KEYS if isinstance(value := event["event_data"].get(key), str)}

        # A group no longer shared with is no longer among the permissions: one more lookup covers them all.
        unknown = {group_id for event in events for group_id in share_groups(event)} - its_groups
        its_groups = its_groups | self.group_access_gateway.groups_among(principal_id, unknown)
        return [
            event
            for event in events
            if (
                str(event["actor_principal_id"]) == str(principal_id)
                and event["event_type"] not in _NOT_THE_ACTOR_S_OWN
            )
            or share_groups(event) & its_groups
        ]

    def _has_live_access(self, its_groups: set[UUID], all_permissions: GroupPermissions) -> bool:
        # The history names who reached the password and when it was shared,
        # so it has to lapse with the access it documents. Keeping it open
        # once the share expired would make the revocation only partial.
        now = self.time_gateway.get_current_time()
        return any(access.grants_read(now) for group_id, access in all_permissions.items() if group_id in its_groups)
