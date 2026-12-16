from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import override
from uuid import UUID, uuid4

from identity_access_management_context.application.commands import ListServiceAccountsCommand
from identity_access_management_context.application.gateways import (
    GroupMemberRepository,
    GroupRepository,
    ServiceAccountEventRepository,
    ServiceAccountLifecycleFacts,
    ServiceAccountRepository,
    TokenCredentialRecordRepository,
    UserRepository,
)
from identity_access_management_context.application.responses import (
    ListServiceAccountsResponse,
    ServiceAccountSummaryResponse,
)
from identity_access_management_context.application.services import ServiceAccountPermissionService
from identity_access_management_context.domain.entities import ServiceAccount, TokenCredentialRecord
from identity_access_management_context.domain.events import ServiceAccountsListedEvent
from identity_access_management_context.domain.value_objects import ServiceAccountTokenInactivity
from shared_kernel.application.gateways import DomainEventPublisher, TimeGateway
from shared_kernel.domain.services import AdminPermissionChecker

from ._use_case import ServiceAccountUseCase


class ListServiceAccountsUseCase(
    ServiceAccountUseCase[ListServiceAccountsCommand, ServiceAccountsListedEvent, ListServiceAccountsResponse]
):
    _user_repository: UserRepository
    _group_repository: GroupRepository
    _group_member_repository: GroupMemberRepository
    _max_active_accounts: int
    _token_credential_record_repository: TokenCredentialRecordRepository
    _inactivity: ServiceAccountTokenInactivity

    def __init__(
        self,
        service_account_repository: ServiceAccountRepository,
        token_credential_record_repository: TokenCredentialRecordRepository,
        permission_service: ServiceAccountPermissionService,
        event_publisher: DomainEventPublisher,
        service_account_event_repository: ServiceAccountEventRepository,
        time_provider: TimeGateway,
        user_repository: UserRepository,
        group_repository: GroupRepository,
        group_member_repository: GroupMemberRepository,
        max_active_accounts: int,
        service_account_token_inactivity_seconds: int,
    ):
        super().__init__(
            service_account_repository,
            permission_service,
            event_publisher,
            service_account_event_repository,
            time_provider,
        )
        self._user_repository = user_repository
        self._group_repository = group_repository
        self._group_member_repository = group_member_repository
        self._max_active_accounts = max_active_accounts
        self._token_credential_record_repository = token_credential_record_repository
        self._inactivity = ServiceAccountTokenInactivity.from_seconds(service_account_token_inactivity_seconds)

    def _readable_group_ids(self, command: ListServiceAccountsCommand) -> Sequence[UUID]:
        """Return the groups this listing covers, refusing one the caller cannot manage."""
        if command.group_id is not None:
            self._permissions.ensure_user_can_manage_group(command.requesting_user, command.group_id)
            return (command.group_id,)

        # An administrator manages every group, so an unscoped listing spans them all.
        if AdminPermissionChecker.is_admin(command.requesting_user):
            return [group.id for group in self._group_repository.get_all()]

        return self._group_member_repository.get_group_ids_owned_by(command.requesting_user.user_id)

    def _expiry(
        self, accounts: Sequence[ServiceAccount], facts: Sequence[ServiceAccountLifecycleFacts], now: datetime
    ) -> tuple[dict[UUID, datetime], set[UUID]]:
        """When each active account stops authenticating unless used before, and which already have."""
        issued_at = {
            account.id: fact.last_rotated_at or fact.created_at
            for account, fact in zip(accounts, facts, strict=True)
            if account.is_active
        }
        records_by_account: dict[UUID, list[TokenCredentialRecord]] = defaultdict(list)
        for record in self._token_credential_record_repository.list_by_principal_ids(list(issued_at)):
            records_by_account[record.principal_id].append(record)

        deadlines: dict[UUID, datetime] = {}
        idle: set[UUID] = set()
        for account_id, records in records_by_account.items():
            # The latest one: an account works as long as any of its tokens does.
            account_deadlines = [
                deadline
                for record in records
                if (deadline := self._inactivity.deadline(record.last_used_at, issued_at[account_id])) is not None
            ]
            if account_deadlines:
                deadlines[account_id] = max(account_deadlines)
            if all(self._inactivity.is_idle(record.last_used_at, issued_at[account_id], now) for record in records):
                idle.add(account_id)
        return deadlines, idle

    @override
    def _execute(
        self, command: ListServiceAccountsCommand
    ) -> tuple[ServiceAccountsListedEvent, ListServiceAccountsResponse]:
        # Retrieve the service accounts
        group_ids = self._readable_group_ids(command)
        accounts = tuple(self._repository.list_for_groups(group_ids))
        facts = self._event_repository.get_lifecycle_facts(tuple(account.id for account in accounts))

        # Get user names
        # NOTE: Repositories should handle bulk queries to avoid such loops
        display_names: dict = {}
        creator_ids = {fact.created_by_principal_id for fact in facts if fact.created_by_principal_id}
        for creator_id in creator_ids:
            user = self._user_repository.get_by_id(creator_id)
            display_names[creator_id] = user.name if user is not None else None

        deadlines, idle = self._expiry(accounts, facts, self._time_provider.get_current_time())

        # One membership query for every listed group, rather than one per group.
        issuer_pairs = {
            (account.group_id, fact.token_issued_by_principal_id)
            for account, fact in zip(accounts, facts, strict=True)
            if account.is_active and fact.token_issued_by_principal_id is not None
        }
        current_memberships = self._group_member_repository.memberships_among(issuer_pairs)

        def issued_by_former_member(account: ServiceAccount, fact: ServiceAccountLifecycleFacts) -> bool:
            if not account.is_active or fact.token_issued_by_principal_id is None:
                return False
            return (account.group_id, fact.token_issued_by_principal_id) not in current_memberships

        summaries = tuple(
            ServiceAccountSummaryResponse(
                id=account.id,
                group_id=account.group_id,
                name=account.name,
                created_by_principal_id=fact.created_by_principal_id,
                created_by_user_name=display_names.get(fact.created_by_principal_id),
                created_at=fact.created_at,
                revoked_at=account.revoked_at,
                last_rotated_at=fact.last_rotated_at,
                last_used_at=account.last_used_at,
                expires_if_unused_at=deadlines.get(account.id),
                idle_expired=account.id in idle,
                issued_by_former_member=issued_by_former_member(account, fact),
            )
            for account, fact in zip(accounts, facts, strict=True)
        )

        # Sort summaries
        dated_summaries = sorted(
            filter(lambda s: s.created_at is not None, summaries),
            key=lambda s: s.created_at,  # type: ignore
            reverse=True,
        )  # pyright: ignore[reportCallIssue]
        undated_summaries = [s for s in summaries if s.created_at is None]

        event = ServiceAccountsListedEvent(
            event_id=uuid4(),
            occurred_on=self._time_provider.get_current_time(),
            actor_principal_id=command.requesting_user.user_id,
            group_id=command.group_id,
        )
        # Counted on the accounts rather than the summaries: the account row is the
        # credential itself, while a summary depends on a creation event that may be missing.
        active = sum(1 for account in accounts if account.is_active)

        response = ListServiceAccountsResponse(
            items=tuple(dated_summaries + undated_summaries),
            active=active,
            max_active=self._max_active_accounts,
        )

        return event, response
