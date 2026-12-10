from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import override
from uuid import UUID

from sqlalchemy import or_
from sqlmodel import Session, func, select, update

from identity_access_management_context.adapters.secondary.sql.model.group_model import GroupTable
from identity_access_management_context.adapters.secondary.sql.model.principal_model import (
    PrincipalKind,
    PrincipalTable,
)
from identity_access_management_context.adapters.secondary.sql.model.service_account_model import (
    ServiceAccountPrincipalTable,
)
from identity_access_management_context.application.gateways import (
    CannotRevokeServiceAccount,
    ServiceAccountRepository,
)
from identity_access_management_context.domain.entities import ServiceAccount
from shared_kernel.adapters.secondary.sql import SQLBaseRepository
from shared_kernel.utils import to_naive_utc
from shared_kernel.utils.naive_utc import as_utc


class SqlServiceAccountRepository(SQLBaseRepository, ServiceAccountRepository):
    """Service accounts, stored as a principal registry row plus their account details."""

    def __init__(self, session: Session):
        super().__init__(session)

    @staticmethod
    def _to_entity(row: ServiceAccountPrincipalTable) -> ServiceAccount:
        """Map the persistence row onto the domain entity."""
        return ServiceAccount(
            id=row.principal_id,
            group_id=row.group_id,
            name=row.name,
            revoked_at=as_utc(row.revoked_at),
            last_used_at=as_utc(row.last_used_at),
        )

    @override
    def create(self, accounts: Iterable[ServiceAccount]) -> None:
        accounts = list(accounts)
        # The registry rows and the details are the same principals: committed together.
        self._session.add_all(PrincipalTable(id=account.id, kind=PrincipalKind.SERVICE_ACCOUNT) for account in accounts)
        rows = [
            ServiceAccountPrincipalTable(
                principal_id=account.id,
                group_id=account.group_id,
                name=account.name,
                revoked_at=to_naive_utc(account.revoked_at),
                last_used_at=to_naive_utc(account.last_used_at),
            )
            for account in accounts
        ]
        self._session.add_all(rows)
        self.commit()

    @override
    def get_by_ids(self, ids: Sequence[UUID]) -> Sequence[ServiceAccount | None]:
        query = select(ServiceAccountPrincipalTable).where(ServiceAccountPrincipalTable.principal_id.in_(ids))  # type: ignore[attr-defined]
        rows = self._session.exec(query).all()
        accounts_by_id = {row.principal_id: self._to_entity(row) for row in rows}

        # One slot per requested id, empty where there is no such account.
        return [accounts_by_id.get(account_id) for account_id in ids]

    @override
    def list_for_groups(self, group_ids: Sequence[UUID]) -> Iterable[ServiceAccount]:
        query = select(ServiceAccountPrincipalTable).where(ServiceAccountPrincipalTable.group_id.in_(group_ids))  # type: ignore[attr-defined]
        rows = self._session.exec(query).all()
        return [self._to_entity(row) for row in rows]

    @override
    def count_active_for_update(self, group_id: UUID) -> int:
        # The group row, not the account rows: with no active account yet there would be nothing to lock.
        # SQLite ignores FOR UPDATE; the guarantee holds on PostgreSQL.
        self._session.exec(select(GroupTable.id).where(GroupTable.id == group_id).with_for_update()).first()
        statement = select(func.count()).where(
            ServiceAccountPrincipalTable.group_id == group_id,
            ServiceAccountPrincipalTable.revoked_at.is_(None),  # type: ignore[union-attr]
        )
        return self._session.exec(statement).one()

    @override
    def record_use(self, service_account_id: UUID, now: datetime) -> None:
        naive_now = to_naive_utc(now)
        # One conditional UPDATE: never moves the date backwards, never reads first.
        self.execute_and_commit(
            update(ServiceAccountPrincipalTable)
            .where(
                ServiceAccountPrincipalTable.principal_id == service_account_id,
                or_(
                    ServiceAccountPrincipalTable.last_used_at.is_(None),  # type: ignore[union-attr]
                    ServiceAccountPrincipalTable.last_used_at < naive_now,  # type: ignore[operator]
                ),
            )
            .values(last_used_at=naive_now)
        )

    @override
    def revoke(self, ids: Iterable[UUID], now: datetime) -> None:
        account_ids = list(ids)

        statement = (
            update(ServiceAccountPrincipalTable)
            .where(
                ServiceAccountPrincipalTable.principal_id.in_(account_ids),  # type: ignore[attr-defined]
                ServiceAccountPrincipalTable.revoked_at.is_(None),  # type: ignore[union-attr]
            )
            .values(revoked_at=to_naive_utc(now))
        )
        result = self._session.exec(statement)  # type: ignore[call-overload]

        # Refusing the batch whole keeps an earlier revocation's timestamp intact.
        if result.rowcount != len(account_ids):
            self._session.rollback()
            raise CannotRevokeServiceAccount(self._first_inactive(account_ids))

        self.commit()

    def _first_inactive(self, ids: Sequence[UUID]) -> UUID:
        """Return the first of these ids that is revoked or absent."""
        query = select(ServiceAccountPrincipalTable.principal_id).where(
            ServiceAccountPrincipalTable.principal_id.in_(ids),  # type: ignore[attr-defined]
            ServiceAccountPrincipalTable.revoked_at.is_(None),  # type: ignore[union-attr]
        )
        active_ids = set(self._session.exec(query).all())
        return next(account_id for account_id in ids if account_id not in active_ids)
