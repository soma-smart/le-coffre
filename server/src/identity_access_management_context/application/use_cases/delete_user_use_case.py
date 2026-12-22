import logging
from uuid import UUID

from identity_access_management_context.application.commands import DeleteUserCommand
from identity_access_management_context.application.gateways import (
    AdminEventRepository,
    AuthSessionRepository,
    GroupEventRepository,
    GroupMemberRepository,
    GroupPasswordsPurgeGateway,
    GroupRepository,
    GroupUsageGateway,
    OneTimeLinkRevocationGateway,
    TokenCredentialRecordRepository,
    UserEventRepository,
    UserRepository,
)
from identity_access_management_context.application.services import (
    REVOCATION_REASON_USER_DELETED,
    ExtensionRevocationRecordingService,
    ServiceAccountDepartureNoticeService,
    ServiceAccountRevocationService,
    groups_left_by_user,
)
from identity_access_management_context.domain.entities import Group, PersonalGroup
from identity_access_management_context.domain.events import (
    GroupDeletedEvent,
    OwnerAddedToGroupEvent,
    UserAddedToGroupEvent,
    UserDeletedEvent,
)
from identity_access_management_context.domain.exceptions import (
    CannotDeleteSoleOwnerOfUsedGroupsException,
    CannotHandOverToDeletedUserError,
    CannotHandOverToSelfError,
    GroupDecisionNotApplicableError,
    GroupHandOverFailedError,
    HandOverRecipientNotFoundError,
    UserNotFoundError,
)
from identity_access_management_context.domain.value_objects import HandOverGroup
from shared_kernel.application.gateways import DomainEventPublisher, TimeGateway
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.entities import DomainEvent
from shared_kernel.domain.services import AdminPermissionChecker

logger = logging.getLogger(__name__)


class DeleteUserUseCase(TracedUseCase):
    def __init__(
        self,
        user_repository: UserRepository,
        group_repository: GroupRepository,
        group_member_repository: GroupMemberRepository,
        event_publisher: DomainEventPublisher,
        user_event_repository: UserEventRepository,
        one_time_link_revocation_gateway: OneTimeLinkRevocationGateway,
        token_credential_record_repository: TokenCredentialRecordRepository,
        admin_event_repository: AdminEventRepository,
        time_provider: TimeGateway,
        auth_session_repository: AuthSessionRepository,
        service_account_revocation_service: ServiceAccountRevocationService,
        group_usage_gateway: GroupUsageGateway,
        service_account_departure_notice_service: ServiceAccountDepartureNoticeService,
        group_passwords_purge_gateway: GroupPasswordsPurgeGateway,
        group_event_repository: GroupEventRepository,
    ):
        self.user_repository = user_repository
        self.group_repository = group_repository
        self.group_member_repository = group_member_repository
        self.event_publisher = event_publisher
        self._user_event_repository = user_event_repository
        self._one_time_link_revocation_gateway = one_time_link_revocation_gateway
        self._token_credential_record_repository = token_credential_record_repository
        self._admin_event_repository = admin_event_repository
        self._time_provider = time_provider
        self._auth_session_repository = auth_session_repository
        self._service_account_revocation_service = service_account_revocation_service
        self._group_usage_gateway = group_usage_gateway
        self._service_account_departure_notice_service = service_account_departure_notice_service
        self._group_passwords_purge_gateway = group_passwords_purge_gateway
        self._group_event_repository = group_event_repository

    def execute(self, command: DeleteUserCommand) -> None:
        AdminPermissionChecker().ensure_admin(command.requesting_user, "delete users")
        user_id = command.user_id

        # Refused before any side effect. A service account's id would otherwise lose
        # its token below, then fail on the missing user row: an active account left
        # with no token, that its owners cannot renew.
        user = self.user_repository.get_by_id(user_id)
        if user is None:
            raise UserNotFoundError(user_id)

        left = groups_left_by_user(
            user_id, self.group_repository, self.group_member_repository, self._group_usage_gateway.is_group_used
        )
        # A group still in use would lose its passwords along with its last owner, so the
        # admin decides: hand it over, or delete it with its passwords. Checked before any side effect.
        undecided = [group.name for group in left.used_orphans if group.id not in command.group_decisions]
        if undecided:
            raise CannotDeleteSoleOwnerOfUsedGroupsException(user_id, undecided)
        used_orphan_ids = {group.id for group in left.used_orphans}
        for group_id, decision in command.group_decisions.items():
            if group_id not in used_orphan_ids:
                raise GroupDecisionNotApplicableError(group_id)
            if isinstance(decision, HandOverGroup):
                self._check_hand_over(decision, command)

        hand_overs = [
            (group, decision.new_owner_id)
            for group in left.used_orphans
            if isinstance(decision := command.group_decisions[group.id], HandOverGroup)
        ]
        handed_over = [group for group, _ in hand_overs]
        deleted_by_decision = [group for group in left.used_orphans if group not in handed_over]
        orphaned_groups: list[Group] = [*deleted_by_decision, *left.unused_orphans]
        surviving_groups: list[Group] = [*left.surviving, *handed_over]

        # First: a failure further down leaves these groups with an owner, so a retry no longer asks about them.
        for group, new_owner_id in hand_overs:
            self._hand_over(group, new_owner_id, command.requesting_user.user_id)

        # Cut the user's one-time links first. They grant anonymous reads that
        # outlive the account: a link on a password owned by a shared group stays
        # redeemable once its issuer is gone, because the password itself remains.
        # Doing it before the deletion means a later failure leaves the links
        # already dead rather than live and unowned.
        revoked_links = self._one_time_link_revocation_gateway.revoke_all_for_user(user_id)
        if revoked_links:
            logger.info(
                "Revoked one-time links of a deleted user",
                extra={"user_id": str(user_id), "revoked_count": revoked_links},
            )

        # Extension tokens outlive the account the same way, and worse: token
        # validation resolves identity through the SSO table, whose row survives
        # deletion, and skips the session_invalid_before cutoff once the user
        # row is gone. Without this revocation a deleted SSO account keeps
        # reading the vault until the token's absolute expiry, up to 30 days.
        now = self._time_provider.get_current_time()
        revoked_tokens = self._token_credential_record_repository.delete_by_principal_ids([user_id])
        if revoked_tokens:
            ExtensionRevocationRecordingService.record(
                self.event_publisher,
                self._admin_event_repository,
                user_id=user_id,
                actor_user_id=command.requesting_user.user_id,
                token_id=None,
                reason=REVOCATION_REASON_USER_DELETED,
                revoked_count=revoked_tokens,
            )

        # Kill the refresh chains. Access tokens already issued cannot be listed,
        # they die because validation refuses a token whose user row is gone.
        self._auth_session_repository.invalidate_all_for_principal(user_id, now)

        personal_group = self.group_repository.get_by_principal_id(user_id)
        personal_group_id = personal_group.id if personal_group else None

        # Again just before anything is destroyed: someone made an owner of one of these groups
        # since the check above shares its passwords now, so the group stays.
        still_orphaned = [group for group in orphaned_groups if self._is_sole_owner(group, user_id)]
        surviving_groups += [group for group in orphaned_groups if group not in still_orphaned]
        orphaned_groups = still_orphaned
        deleted_by_decision = [group for group in deleted_by_decision if group in still_orphaned]
        self._refuse_if_left_without_owner(surviving_groups, user_id)

        # Revoke the service accounts of every group about to go
        doomed_groups: list[Group | PersonalGroup] = list(orphaned_groups)
        if personal_group is not None:
            doomed_groups.append(personal_group)
        self._service_account_revocation_service.revoke_for_groups(doomed_groups, command.requesting_user.user_id)

        # Before the account goes: a failure here leaves it for the admin to delete again,
        # rather than its passwords readable through their shares with nobody left to manage them.
        if personal_group is not None:
            purged = self._group_passwords_purge_gateway.purge_group_passwords(
                personal_group.id, command.requesting_user.user_id
            )
            if purged:
                logger.info(
                    "Deleted the passwords of a deleted user's personal space",
                    extra={"user_id": str(user_id), "deleted_count": purged},
                )
        for group in deleted_by_decision:
            self._group_passwords_purge_gateway.purge_group_passwords(group.id, command.requesting_user.user_id)

        # They lose the passwords shared with these groups, so their links on them go too, as on leaving.
        left_behind = {
            member.principal_id
            for group in deleted_by_decision
            for member in self.group_member_repository.get_members(group.id)
            if member.principal_id != user_id
        }
        for group in orphaned_groups:
            self.group_member_repository.delete_by_group_id(group.id)
            self.group_repository.delete_group(group.id)
            if group not in deleted_by_decision:
                continue
            # Again, now that nothing can add to it, as for the personal space below. Right away:
            # a retry no longer sees this group if removing the next one fails.
            try:
                self._group_passwords_purge_gateway.purge_group_passwords(group.id, command.requesting_user.user_id)
            except Exception:
                logger.exception("Could not purge a deleted group again", extra={"group_id": str(group.id)})
        # Cleanup first, history after: a failed history write must not skip it.
        for member_id in left_behind:
            try:
                self._one_time_link_revocation_gateway.revoke_unreadable_for_user(member_id)
            except Exception:
                logger.exception(
                    "Could not revoke one-time links after a group deletion", extra={"user_id": str(member_id)}
                )
        for group in deleted_by_decision:
            self._record_group_event(
                GroupDeletedEvent(group_id=group.id, deleted_by_principal_id=command.requesting_user.user_id),
                command.requesting_user.user_id,
                {"group_id": str(group.id)},
            )

        # Again right before the user goes, for a co-owner who left during the steps above.
        self._refuse_if_left_without_owner(surviving_groups, user_id)

        # Remove user from all remaining groups (including as owner/member) in one operation
        self.group_member_repository.remove_principal_from_all_groups(user_id)

        # Takes the user's credentials of every kind with it.
        self.user_repository.delete(user_id)

        event = UserDeletedEvent(
            user_id=user_id,
            deleted_by_principal_id=command.requesting_user.user_id,
            personal_group_id=personal_group_id,
        )
        self.event_publisher.publish(event)
        self._user_event_repository.append_event(
            event_id=event.event_id,
            event_type=type(event).__name__,
            occurred_on=event.occurred_on,
            actor_principal_id=command.requesting_user.user_id,
            event_data={
                "user_id": str(user_id),
                "personal_group_id": str(personal_group_id) if personal_group_id else None,
                "handed_over_groups": [
                    {"group_id": str(group.id), "new_owner_id": str(new_owner_id)} for group, new_owner_id in hand_overs
                ],
                "deleted_groups": [str(group.id) for group in deleted_by_decision],
            },
        )

        # Its passwords were purged above.
        if personal_group:
            self.group_repository.delete_group(personal_group.id)
            # Again, now that nothing can add to it: a password created since the first pass
            # would outlive the account. The deletion is done, so a failure is only logged.
            try:
                self._group_passwords_purge_gateway.purge_group_passwords(
                    personal_group.id, command.requesting_user.user_id
                )
            except Exception:
                logger.exception(
                    "Could not purge the personal space of a deleted user again", extra={"user_id": str(user_id)}
                )

        # Last: a failed notice must not leave the deletion half done.
        try:
            self._service_account_departure_notice_service.notify_departure(user_id, user.name, surviving_groups)
        except Exception:
            logger.exception("Could not notify owners after a user deletion", extra={"user_id": str(user_id)})

    def _check_hand_over(self, decision: HandOverGroup, command: DeleteUserCommand) -> None:
        if decision.new_owner_id == command.requesting_user.user_id:
            raise CannotHandOverToSelfError()
        if decision.new_owner_id == command.user_id:
            raise CannotHandOverToDeletedUserError()
        if self.user_repository.get_by_id(decision.new_owner_id) is None:
            raise HandOverRecipientNotFoundError(decision.new_owner_id)

    def _is_sole_owner(self, group: Group, user_id: UUID) -> bool:
        return (
            self.group_member_repository.is_owner(group.id, user_id)
            and self.group_member_repository.count_owners_for_update(group.id) == 1
        )

    def _refuse_if_left_without_owner(self, surviving_groups: list[Group], user_id: UUID) -> None:
        # A co-owner who left meanwhile, a new owner included, would leave the group without any
        # owner. The account stays and the admin decides again from a new preview.
        now_sole = sorted(group.name for group in surviving_groups if self._is_sole_owner(group, user_id))
        if now_sole:
            raise CannotDeleteSoleOwnerOfUsedGroupsException(user_id, now_sole)

    def _hand_over(self, group: Group, new_owner_id: UUID, admin_id: UUID) -> None:
        event_data = {"group_id": str(group.id), "user_id": str(new_owner_id)}
        events: list[DomainEvent] = []
        if not self.group_member_repository.is_member(group.id, new_owner_id):
            # Joining may give back access to a password: a link that died with that access
            # must be revoked while it is still unreadable.
            self._revoke_links_before_joining(new_owner_id)
            # Straight in as owner: add_member overwrites the role of a membership created meanwhile,
            # and must never lower it.
            self.group_member_repository.add_member(group.id, new_owner_id, is_owner=True)
            events.append(UserAddedToGroupEvent(group_id=group.id, user_id=new_owner_id, added_by_user_id=admin_id))
        elif not self.group_member_repository.promote_to_owner(group.id, new_owner_id):
            # Already promoted meanwhile, and recorded by whoever did it.
            if self.group_member_repository.is_owner(group.id, new_owner_id):
                return
            # They left meanwhile: going on would remove the last owner of a group holding passwords.
            raise GroupHandOverFailedError(group.id, new_owner_id)
        # Its subscriber emails the new owner.
        events.append(OwnerAddedToGroupEvent(group_id=group.id, user_id=new_owner_id, added_by_user_id=admin_id))
        self._record_group_events(events, admin_id, event_data)

    def _revoke_links_before_joining(self, user_id: UUID) -> None:
        try:
            self._one_time_link_revocation_gateway.revoke_unreadable_for_user(user_id)
        except Exception:
            logger.exception("Could not revoke one-time links before a hand-over", extra={"user_id": str(user_id)})

    def _record_group_event(self, event: DomainEvent, actor_id: UUID, event_data: dict) -> None:
        self._record_group_events([event], actor_id, event_data)

    def _record_group_events(self, events: list[DomainEvent], actor_id: UUID, event_data: dict) -> None:
        # Every event is published before any is stored: publishing never raises, so a history
        # failure cannot hold back a notification.
        for event in events:
            self.event_publisher.publish(event)
        for event in events:
            self._group_event_repository.append_event(
                event_id=event.event_id,
                event_type=type(event).__name__,
                occurred_on=event.occurred_on,
                actor_principal_id=actor_id,
                event_data=event_data,
            )
