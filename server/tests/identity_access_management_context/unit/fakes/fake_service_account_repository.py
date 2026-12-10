from collections.abc import Iterable, Sequence
from datetime import datetime
from uuid import UUID

from identity_access_management_context.application.gateways import (
    CannotRevokeServiceAccount,
    ServiceAccountRepository,
)
from identity_access_management_context.domain.entities import ServiceAccount


class FakeServiceAccountRepository(ServiceAccountRepository):
    """In-memory service account repository for testing.

    Refuses the same writes the SQL adapter refuses, or the unit suite would stay
    green while production behaved differently.
    """

    def __init__(self):
        self.accounts: dict[UUID, ServiceAccount] = {}
        self.counted_for_update: list[UUID] = []

    def create(self, accounts: Iterable[ServiceAccount]) -> None:
        for account in accounts:
            self.accounts[account.id] = account

    def get_by_ids(self, ids: Sequence[UUID]) -> Sequence[ServiceAccount | None]:
        # One slot per requested id, empty where there is no such account.
        return [self.accounts.get(account_id) for account_id in ids]

    def list_for_groups(self, group_ids: Sequence[UUID]) -> Iterable[ServiceAccount]:
        wanted = set(group_ids)
        return [account for account in self.accounts.values() if account.group_id in wanted]

    def count_active_for_update(self, group_id: UUID) -> int:
        self.counted_for_update.append(group_id)
        return sum(1 for account in self.accounts.values() if account.group_id == group_id and account.is_active)

    def record_use(self, service_account_id: UUID, now: datetime) -> None:
        account = self.accounts.get(service_account_id)
        if account is not None and (account.last_used_at is None or account.last_used_at < now):
            account.last_used_at = now

    def revoke(self, ids: Iterable[UUID], now: datetime) -> None:
        ids = list(ids)
        for account_id in ids:
            account = self.accounts.get(account_id)
            if account is None or not account.is_active:
                raise CannotRevokeServiceAccount(account_id)
        for account_id in ids:
            self.accounts[account_id].revoked_at = now
