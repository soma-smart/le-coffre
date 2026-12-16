import logging
from uuid import UUID

from identity_access_management_context.application.commands import (
    RemoveUserFromGroupCommand,
)
from identity_access_management_context.application.gateways import (
    GroupEventRepository,
    GroupMemberRepository,
    GroupRepository,
    OneTimeLinkRevocationGateway,
    UserRepository,
)
from identity_access_management_context.application.services import ServiceAccountDepartureNoticeService
from identity_access_management_context.domain.entities import Group
from identity_access_management_context.domain.events import UserRemovedFromGroupEvent
from identity_access_management_context.domain.exceptions import (
    CannotModifyPersonalGroupException,
    CannotRemoveLastOwnerException,
    CannotRemoveOwnerException,
    GroupNotFoundException,
    UserNotMemberOfGroupException,
    UserNotOwnerOfGroupException,
)
from shared_kernel.application.gateways import DomainEventPublisher
from shared_kernel.application.tracing import TracedUseCase

logger = logging.getLogger(__name__)


class RemoveUserFromGroupUseCase(TracedUseCase):
    def __init__(
        self,
        user_repository: UserRepository,
        group_repository: GroupRepository,
        group_member_repository: GroupMemberRepository,
        event_publisher: DomainEventPublisher,
        group_event_repository: GroupEventRepository,
        one_time_link_revocation_gateway: OneTimeLinkRevocationGateway,
        service_account_departure_notice_service: ServiceAccountDepartureNoticeService,
    ):
        self.user_repository = user_repository
        self.group_repository = group_repository
        self.group_member_repository = group_member_repository
        self._event_publisher = event_publisher
        self._group_event_repository = group_event_repository
        self._one_time_link_revocation_gateway = one_time_link_revocation_gateway
        self._service_account_departure_notice_service = service_account_departure_notice_service

    def execute(self, command: RemoveUserFromGroupCommand) -> None:
        group = self.group_repository.get_by_id(command.group_id)
        if group is None:
            raise GroupNotFoundException(command.group_id)

        if group.is_personal:
            raise CannotModifyPersonalGroupException(command.group_id)

        is_self_removal = command.requester_id == command.user_id
        if not is_self_removal and not self.group_member_repository.is_owner(command.group_id, command.requester_id):
            raise UserNotOwnerOfGroupException(command.requester_id, command.group_id)

        if not self.group_member_repository.is_member(command.group_id, command.user_id):
            raise UserNotMemberOfGroupException(command.user_id, command.group_id)

        if not self.group_member_repository.is_owner(command.group_id, command.user_id):
            # Conditional delete: a promotion since the read above leaves the row in place.
            if self.group_member_repository.remove_non_owner_member(command.group_id, command.user_id):
                self._record_removal(command, group)
                return
            if not self.group_member_repository.is_member(command.group_id, command.user_id):
                raise UserNotMemberOfGroupException(command.user_id, command.group_id)

        if not is_self_removal:
            raise CannotRemoveOwnerException(command.user_id, command.group_id)
        # Locking read: two owners leaving at once must not both pass and orphan the group.
        if self.group_member_repository.count_owners_for_update(command.group_id) <= 1:
            raise CannotRemoveLastOwnerException(command.user_id, command.group_id)

        self.group_member_repository.remove_member(command.group_id, command.user_id)
        self._record_removal(command, group)

    def _record_removal(self, command: RemoveUserFromGroupCommand, group: Group) -> None:
        event = UserRemovedFromGroupEvent(
            group_id=command.group_id,
            user_id=command.user_id,
            removed_by_user_id=command.requester_id,
        )
        self._event_publisher.publish(event)
        self._group_event_repository.append_event(
            event_id=event.event_id,
            event_type=type(event).__name__,
            occurred_on=event.occurred_on,
            actor_principal_id=command.requester_id,
            event_data={"group_id": str(command.group_id), "user_id": str(command.user_id)},
        )
        self._revoke_links_the_leaver_can_no_longer_read(command.user_id)
        # Last: its lookups are the likeliest to fail, and the listing flags such tokens anyway.
        self._notify_owners_of_tokens_issued_by_the_leaver(command.user_id, group)

    def _notify_owners_of_tokens_issued_by_the_leaver(self, user_id: UUID, group: Group) -> None:
        # The removal is committed by now: a failed notice must neither turn it into an error nor skip what follows.
        try:
            user = self.user_repository.get_by_id(user_id)
            if user is not None:
                self._service_account_departure_notice_service.notify_departure(user.id, user.name, [group])
        except Exception:
            logger.exception("Could not notify owners after a group departure", extra={"user_id": str(user_id)})

    def _revoke_links_the_leaver_can_no_longer_read(self, user_id: UUID) -> None:
        # Opening such a link is already refused; revoking only updates the
        # listings and frees cap slots. The removal is committed by now, so a
        # failure here must neither turn it into an error nor skip its event.
        try:
            self._one_time_link_revocation_gateway.revoke_unreadable_for_user(user_id)
        except Exception:
            logger.exception("Could not revoke one-time links after a group departure", extra={"user_id": str(user_id)})
