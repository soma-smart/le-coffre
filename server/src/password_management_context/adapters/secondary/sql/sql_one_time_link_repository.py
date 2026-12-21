from collections.abc import Collection
from datetime import datetime
from uuid import UUID

from sqlalchemy import func
from sqlmodel import Session, select, update

from password_management_context.adapters.secondary.sql.model.one_time_link import (
    OneTimeLinkTable,
)
from password_management_context.application.gateways import OneTimeLinkRepository
from password_management_context.domain.entities import OneTimeLink
from password_management_context.domain.value_objects import OneTimeLinkRevocationReason
from shared_kernel.adapters.secondary.sql import SQLBaseRepository
from shared_kernel.utils import as_utc, to_naive_utc


def _to_entity(row: OneTimeLinkTable) -> OneTimeLink:
    """Map the persistence row onto the domain entity.

    Explicit rather than returning the ORM object, so callers never end up
    holding a live session-bound row behind a domain-typed signature.
    """
    return OneTimeLink(
        id=row.id,
        password_id=row.password_id,
        token_hash=row.token_hash,
        created_by_principal_id=row.created_by_principal_id,
        created_at=as_utc(row.created_at),  # type: ignore[arg-type]
        expires_at=as_utc(row.expires_at),  # type: ignore[arg-type]
        read_at=as_utc(row.read_at),
        revoked_at=as_utc(row.revoked_at),
        revocation_reason=OneTimeLinkRevocationReason(row.revocation_reason) if row.revocation_reason else None,
    )


class SqlOneTimeLinkRepository(SQLBaseRepository, OneTimeLinkRepository):
    """SQL implementation of the one-time link repository"""

    def __init__(self, session: Session):
        super().__init__(session)

    def add(self, link: OneTimeLink) -> None:
        row = OneTimeLinkTable(
            id=link.id,
            password_id=link.password_id,
            token_hash=link.token_hash,
            created_by_principal_id=link.created_by_principal_id,
            created_at=to_naive_utc(link.created_at),
            expires_at=to_naive_utc(link.expires_at),
            read_at=to_naive_utc(link.read_at),
            revoked_at=to_naive_utc(link.revoked_at),
            revocation_reason=link.revocation_reason,
        )
        self._session.add(row)
        self.commit()

    def get_by_id(self, link_id: UUID) -> OneTimeLink | None:
        row = self._session.get(OneTimeLinkTable, link_id)
        return _to_entity(row) if row else None

    def get_by_token_hash(self, token_hash: str) -> OneTimeLink | None:
        row = self._session.exec(select(OneTimeLinkTable).where(OneTimeLinkTable.token_hash == token_hash)).first()
        return _to_entity(row) if row else None

    def list_for_password(self, password_id: UUID, limit: int) -> list[OneTimeLink]:
        query = (
            select(OneTimeLinkTable)
            .where(OneTimeLinkTable.password_id == password_id)
            .order_by(OneTimeLinkTable.created_at.desc())  # type: ignore[attr-defined]
            .limit(limit)
        )
        return [_to_entity(row) for row in self._session.exec(query).all()]

    def list_active_for_password(self, password_id: UUID, now: datetime, limit: int | None) -> list[OneTimeLink]:
        query = (
            select(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.password_id == password_id,
                OneTimeLinkTable.read_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.revoked_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.expires_at > to_naive_utc(now),
            )
            .order_by(OneTimeLinkTable.created_at.desc())  # type: ignore[attr-defined]
        )
        if limit is not None:
            query = query.limit(limit)
        return [_to_entity(row) for row in self._session.exec(query).all()]

    def count_for_password(self, password_id: UUID) -> int:
        statement = (
            select(func.count()).select_from(OneTimeLinkTable).where(OneTimeLinkTable.password_id == password_id)
        )
        return self._session.exec(statement).one()  # type: ignore[call-overload]

    def count_active_for_password(self, password_id: UUID, now: datetime) -> int:
        # Counted in SQL rather than by loading and filtering rows: this runs on
        # every link creation, and the row set is unbounded over a password's life.
        #
        # The column is naive UTC, so the bound value is stripped to naive UTC
        # explicitly. Drivers do that truncation for us today, but relying on it
        # would make the comparison silently driver-dependent, and a comparison
        # that skews here under-counts active links and lets the cap be exceeded.
        statement = (
            select(func.count())
            .select_from(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.password_id == password_id,
                OneTimeLinkTable.read_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.revoked_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.expires_at > to_naive_utc(now),
            )
        )
        return self._session.exec(statement).one()  # type: ignore[call-overload]

    def count_all(self) -> int:
        return self._session.exec(select(func.count()).select_from(OneTimeLinkTable)).one()  # type: ignore[call-overload]

    def count_active_all(self, now: datetime) -> int:
        statement = (
            select(func.count())
            .select_from(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.read_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.revoked_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.expires_at > to_naive_utc(now),
            )
        )
        return self._session.exec(statement).one()  # type: ignore[call-overload]

    def _redeemable_only(self, now: datetime):
        """WHERE fragment shared by every "active links" query in this adapter."""
        return (
            OneTimeLinkTable.read_at.is_(None),  # type: ignore[union-attr]
            OneTimeLinkTable.revoked_at.is_(None),  # type: ignore[union-attr]
            OneTimeLinkTable.expires_at > to_naive_utc(now),
        )

    def list_all(self, now: datetime, include_inactive: bool, limit: int) -> list[OneTimeLink]:
        query = select(OneTimeLinkTable)
        if not include_inactive:
            query = query.where(*self._redeemable_only(now))
        query = query.order_by(OneTimeLinkTable.created_at.desc()).limit(limit)  # type: ignore[attr-defined]
        return [_to_entity(row) for row in self._session.exec(query).all()]

    def count_all_matching(self, now: datetime, include_inactive: bool) -> int:
        statement = select(func.count()).select_from(OneTimeLinkTable)
        if not include_inactive:
            statement = statement.where(*self._redeemable_only(now))
        return self._session.exec(statement).one()  # type: ignore[call-overload]

    def list_for_creator(
        self, created_by_principal_id: UUID, now: datetime, include_inactive: bool, limit: int | None
    ) -> list[OneTimeLink]:
        query = select(OneTimeLinkTable).where(OneTimeLinkTable.created_by_principal_id == created_by_principal_id)
        if not include_inactive:
            query = query.where(*self._redeemable_only(now))
        query = query.order_by(OneTimeLinkTable.created_at.desc())  # type: ignore[attr-defined]
        if limit is not None:
            query = query.limit(limit)
        return [_to_entity(row) for row in self._session.exec(query).all()]

    def count_for_creator(self, created_by_principal_id: UUID, now: datetime, include_inactive: bool) -> int:
        statement = (
            select(func.count())
            .select_from(OneTimeLinkTable)
            .where(OneTimeLinkTable.created_by_principal_id == created_by_principal_id)
        )
        if not include_inactive:
            statement = statement.where(*self._redeemable_only(now))
        return self._session.exec(statement).one()  # type: ignore[call-overload]

    def revoke_active_for_password(
        self, password_id: UUID, now: datetime, reason: OneTimeLinkRevocationReason | None = None
    ) -> int:
        statement = (
            update(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.password_id == password_id,  # type: ignore[arg-type]
                *self._redeemable_only(now),
            )
            .values(revoked_at=to_naive_utc(now), revocation_reason=reason)
        )
        result = self._session.exec(statement)  # type: ignore[call-overload]
        self.commit()
        return result.rowcount

    def revoke_all_for_creator(self, created_by_principal_id: UUID, now: datetime) -> int:
        # Same guard as the single revoke: an already-read link keeps its read
        # timestamp, which is the audit trail of an actual disclosure.
        statement = (
            update(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.created_by_principal_id == created_by_principal_id,  # type: ignore[arg-type]
                OneTimeLinkTable.read_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.revoked_at.is_(None),  # type: ignore[union-attr]
            )
            .values(revoked_at=to_naive_utc(now))
        )
        result = self._session.exec(statement)  # type: ignore[call-overload]
        self.commit()
        return result.rowcount

    def revoke_active_for_creator_on_passwords(
        self,
        created_by_principal_id: UUID,
        password_ids: Collection[UUID],
        now: datetime,
        reason: OneTimeLinkRevocationReason | None = None,
    ) -> int:
        if not password_ids:
            return 0
        statement = (
            update(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.created_by_principal_id == created_by_principal_id,  # type: ignore[arg-type]
                OneTimeLinkTable.password_id.in_(list(password_ids)),  # type: ignore[attr-defined]
                *self._redeemable_only(now),
            )
            .values(revoked_at=to_naive_utc(now), revocation_reason=reason)
        )
        result = self._session.exec(statement)  # type: ignore[call-overload]
        self.commit()
        return result.rowcount

    def consume(self, link_id: UUID, now: datetime) -> bool:
        # One conditional UPDATE, not a read-then-write. The WHERE clause is the
        # concurrency guard: whichever transaction gets rowcount 1 is the single
        # reader, everyone else gets 0 and is told the link is already used.
        statement = (
            update(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.id == link_id,  # type: ignore[arg-type]
                OneTimeLinkTable.read_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.revoked_at.is_(None),  # type: ignore[union-attr]
            )
            .values(read_at=to_naive_utc(now))
        )
        result = self._session.exec(statement)  # type: ignore[call-overload]
        self.commit()
        return result.rowcount == 1

    def revoke(self, link_id: UUID, now: datetime) -> bool:
        # Same guard as consume: a revoke must never land on a link that was
        # already read, or it would erase the read timestamp from the audit trail.
        statement = (
            update(OneTimeLinkTable)
            .where(
                OneTimeLinkTable.id == link_id,  # type: ignore[arg-type]
                OneTimeLinkTable.read_at.is_(None),  # type: ignore[union-attr]
                OneTimeLinkTable.revoked_at.is_(None),  # type: ignore[union-attr]
            )
            .values(revoked_at=to_naive_utc(now))
        )
        result = self._session.exec(statement)  # type: ignore[call-overload]
        self.commit()
        return result.rowcount == 1

    def delete_for_password(self, password_id: UUID) -> None:
        rows = self._session.exec(select(OneTimeLinkTable).where(OneTimeLinkTable.password_id == password_id)).all()
        for row in rows:
            self._session.delete(row)
        self.commit()
