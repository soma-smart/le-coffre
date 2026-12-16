from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from identity_access_management_context.application.gateways import (
    GroupMemberRepository,
    ServiceAccountEventRepository,
    ServiceAccountRepository,
)
from identity_access_management_context.domain.entities import Group
from identity_access_management_context.domain.events import ServiceAccountIssuerLeftGroupEvent
from shared_kernel.application.gateways import DomainEventPublisher


@dataclass
class ServiceAccountDepartureNoticeService:
    """Tells a group's remaining owners which tokens were issued by someone who just left.

    The tokens are left working on purpose: revoking them would break whatever
    automation uses them. The owners decide whether to renew or revoke.
    """

    service_account_repository: ServiceAccountRepository
    service_account_event_repository: ServiceAccountEventRepository
    group_member_repository: GroupMemberRepository
    event_publisher: DomainEventPublisher

    def notify_departure(self, departed_user_id: UUID, departed_user_name: str, groups: Sequence[Group]) -> int:
        """Publish one notice per group where the departed user issued an active token.

        Call it once the user is out of the groups. Returns how many accounts are concerned.
        """
        if not groups:
            return 0

        accounts = tuple(
            account
            for account in self.service_account_repository.list_for_groups([group.id for group in groups])
            if account.is_active
        )
        facts = self.service_account_event_repository.get_lifecycle_facts([account.id for account in accounts])
        concerned = [
            account
            for account, fact in zip(accounts, facts, strict=True)
            if fact.token_issued_by_principal_id == departed_user_id
        ]

        for group in groups:
            names = sorted(account.name for account in concerned if account.group_id == group.id)
            if not names:
                continue
            remaining_owner_ids = [
                member.principal_id
                for member in self.group_member_repository.get_members(group.id)
                if member.is_owner and member.principal_id != departed_user_id
            ]
            self.event_publisher.publish(
                ServiceAccountIssuerLeftGroupEvent(
                    group_id=group.id,
                    group_name=group.name,
                    departed_user_id=departed_user_id,
                    departed_user_name=departed_user_name,
                    service_account_names=names,
                    remaining_owner_ids=remaining_owner_ids,
                )
            )

        return len(concerned)
