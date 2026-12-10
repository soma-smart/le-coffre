from collections.abc import Collection
from uuid import UUID

from sqlmodel import Session, delete, select, update

from identity_access_management_context.application.gateways import (
    GroupMemberRepository,
)
from identity_access_management_context.domain.entities import GroupMember
from shared_kernel.adapters.secondary.sql import SQLBaseRepository

from .model.group_member_model import GroupMemberTable


class SqlGroupMemberRepository(SQLBaseRepository, GroupMemberRepository):
    def __init__(self, session: Session):
        super().__init__(session)

    def add_member(self, group_id: UUID, principal_id: UUID, is_owner: bool) -> None:
        """Add a member to a group."""
        # Check if member already exists
        statement = select(GroupMemberTable).where(
            GroupMemberTable.group_id == group_id,
            GroupMemberTable.principal_id == principal_id,
        )
        existing = self._session.exec(statement).first()

        if existing:
            # Update existing member
            existing.is_owner = is_owner
            self._session.add(existing)  # Explicitly add to session
            self._session.flush()  # Flush before commit
        else:
            # Add new member
            member = GroupMemberTable(
                group_id=group_id,
                principal_id=principal_id,
                is_owner=is_owner,
            )
            self._session.add(member)

        self.commit()
        if existing:
            self._session.refresh(existing)  # Refresh to ensure changes are persisted

    def remove_member(self, group_id: UUID, principal_id: UUID) -> None:
        """Remove a member from a group."""
        statement = delete(GroupMemberTable).where(
            GroupMemberTable.group_id == group_id,
            GroupMemberTable.principal_id == principal_id,
        )
        self._session.execute(statement)
        self.commit()

    def remove_non_owner_member(self, group_id: UUID, principal_id: UUID) -> bool:
        """Atomically remove a non-owner member; see Protocol docstring."""
        statement = delete(GroupMemberTable).where(
            GroupMemberTable.group_id == group_id,
            GroupMemberTable.principal_id == principal_id,
            GroupMemberTable.is_owner.is_(False),
        )
        result = self._session.execute(statement)
        self.commit()
        return result.rowcount > 0

    def is_member(self, group_id: UUID, principal_id: UUID) -> bool:
        """Check if a user is a member of a group."""
        statement = select(GroupMemberTable).where(
            GroupMemberTable.group_id == group_id,
            GroupMemberTable.principal_id == principal_id,
        )
        result = self._session.exec(statement).first()
        return result is not None

    def is_owner(self, group_id: UUID, principal_id: UUID) -> bool:
        """Check if a user is an owner of a group."""
        statement = select(GroupMemberTable).where(
            GroupMemberTable.group_id == group_id,
            GroupMemberTable.principal_id == principal_id,
        )
        result = self._session.exec(statement).first()
        return result is not None and result.is_owner

    def promote_to_owner(self, group_id: UUID, principal_id: UUID) -> bool:
        """Atomically mark an existing member as owner; see Protocol docstring for the concurrency guarantee."""
        statement = (
            update(GroupMemberTable)
            .where(
                GroupMemberTable.group_id == group_id,
                GroupMemberTable.principal_id == principal_id,
                GroupMemberTable.is_owner.is_(False),
            )
            .values(is_owner=True)
        )
        result = self._session.execute(statement)
        self.commit()
        return result.rowcount > 0

    def get_members(self, group_id: UUID) -> list[GroupMember]:
        """Get all members of a group."""
        statement = select(GroupMemberTable).where(GroupMemberTable.group_id == group_id)
        results = self._session.exec(statement).all()
        return [
            GroupMember(
                group_id=result.group_id,
                principal_id=result.principal_id,
                is_owner=result.is_owner,
            )
            for result in results
        ]

    def memberships_among(self, pairs: Collection[tuple[UUID, UUID]]) -> set[tuple[UUID, UUID]]:
        """One query for every pair; the cross product it may return is narrowed to the pairs asked."""
        if not pairs:
            return set()
        wanted = set(pairs)
        statement = select(GroupMemberTable.group_id, GroupMemberTable.principal_id).where(
            GroupMemberTable.group_id.in_({group_id for group_id, _ in wanted}),  # type: ignore[attr-defined]
            GroupMemberTable.principal_id.in_({principal_id for _, principal_id in wanted}),  # type: ignore[attr-defined]
        )
        return {(group_id, principal_id) for group_id, principal_id in self._session.exec(statement).all()} & wanted

    def get_group_ids_owned_by(self, principal_id: UUID) -> list[UUID]:
        """Return the ids of every group this user owns."""
        statement = select(GroupMemberTable.group_id).where(
            GroupMemberTable.principal_id == principal_id,
            GroupMemberTable.is_owner.is_(True),  # type: ignore[union-attr]
        )
        return list(self._session.exec(statement).all())

    def count_owners(self, group_id: UUID) -> int:
        """Count the number of owners in a group."""
        statement = select(GroupMemberTable).where(
            GroupMemberTable.group_id == group_id,
            GroupMemberTable.is_owner.is_(True),
        )
        results = self._session.exec(statement).all()
        return len(results)

    def count_owners_for_update(self, group_id: UUID) -> int:
        """Count the number of owners in a group, locking those rows for the
        rest of the current transaction (SELECT ... FOR UPDATE). No-ops on
        SQLite (used for local dev/tests), which doesn't support row locks;
        the transactional protection only applies against Postgres.
        """
        statement = (
            select(GroupMemberTable)
            .where(
                GroupMemberTable.group_id == group_id,
                GroupMemberTable.is_owner.is_(True),
            )
            .with_for_update()
        )
        results = self._session.exec(statement).all()
        return len(results)

    def delete_by_group_id(self, group_id: UUID) -> None:
        statement = select(GroupMemberTable).where(GroupMemberTable.group_id == group_id)
        members = self._session.exec(statement).all()
        for member in members:
            self._session.delete(member)
        self.commit()

    def remove_principal_from_all_groups(self, principal_id: UUID) -> None:
        """Remove a user from all groups they are a member of."""
        statement = delete(GroupMemberTable).where(GroupMemberTable.principal_id == principal_id)
        self._session.exec(statement)
        self.commit()
