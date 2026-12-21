import logging

from identity_access_management_context.application.commands import DeleteUserCommand
from identity_access_management_context.application.gateways import (
    AdminEventRepository,
    AuthSessionRepository,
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
)
from identity_access_management_context.domain.entities import Group, PersonalGroup
from identity_access_management_context.domain.events import UserDeletedEvent
from identity_access_management_context.domain.exceptions import (
    CannotDeleteSoleOwnerOfUsedGroupsException,
    UserNotFoundError,
)
from shared_kernel.application.gateways import DomainEventPublisher, TimeGateway
from shared_kernel.application.tracing import TracedUseCase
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

    def execute(self, command: DeleteUserCommand) -> None:
        AdminPermissionChecker().ensure_admin(command.requesting_user, "delete users")
        user_id = command.user_id

        # Refused before any side effect. A service account's id would otherwise lose
        # its token below, then fail on the missing user row: an active account left
        # with no token, that its owners cannot renew.
        user = self.user_repository.get_by_id(user_id)
        if user is None:
            raise UserNotFoundError(user_id)

        orphaned_groups: list[Group] = []
        surviving_groups: list[Group] = []
        for group in self.group_repository.get_all():
            if group.is_personal or not self.group_member_repository.is_member(group.id, user_id):
                continue
            if (
                self.group_member_repository.is_owner(group.id, user_id)
                and self.group_member_repository.count_owners(group.id) == 1
            ):
                orphaned_groups.append(group)
            else:
                surviving_groups.append(group)

        # A group still in use would lose its passwords along with its last owner,
        # so the admin hands it to another owner first. Refused before any side effect.
        still_used = sorted(
            group.name for group in orphaned_groups if self._group_usage_gateway.is_group_used(group.id)
        )
        if still_used:
            raise CannotDeleteSoleOwnerOfUsedGroupsException(user_id, still_used)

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

        for group in orphaned_groups:
            self.group_member_repository.delete_by_group_id(group.id)
            self.group_repository.delete_group(group.id)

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
