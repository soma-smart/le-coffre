from collections.abc import Collection
from typing import Protocol
from uuid import UUID

from identity_access_management_context.domain.entities import GroupMember


class GroupMemberRepository(Protocol):
    def add_member(self, group_id: UUID, principal_id: UUID, is_owner: bool) -> None:
        """Add a member to a group."""
        ...

    def remove_member(self, group_id: UUID, principal_id: UUID) -> None:
        """Remove a member from a group."""
        ...

    def remove_non_owner_member(self, group_id: UUID, principal_id: UUID) -> bool:
        """Atomically remove a member only if they are not an owner.

        Returns False when nothing was deleted (absent, or promoted since the caller's read).
        """
        ...

    def is_member(self, group_id: UUID, principal_id: UUID) -> bool:
        """Check if a principal is a member of a group."""
        ...

    def is_owner(self, group_id: UUID, principal_id: UUID) -> bool:
        """Check if a principal is an owner of a group."""
        ...

    def promote_to_owner(self, group_id: UUID, principal_id: UUID) -> bool:
        """Atomically mark an existing member as owner.

        Returns True only for the call that actually performed the non-owner -> owner
        transition, so concurrent duplicate promotion requests resolve to exactly one
        winner instead of racing on a separate is_owner() check + add_member() write.
        """
        ...

    def get_members(self, group_id: UUID) -> list[GroupMember]:
        """Get all members of a group."""
        ...

    def memberships_among(self, pairs: Collection[tuple[UUID, UUID]]) -> set[tuple[UUID, UUID]]:
        """Return the (group_id, principal_id) pairs that are current memberships, owners included."""
        ...

    def get_group_ids_owned_by(self, principal_id: UUID) -> list[UUID]:
        """Return the ids of every group this principal owns."""
        ...

    def count_owners(self, group_id: UUID) -> int:
        """Count the number of owners in a group."""
        ...

    def count_owners_for_update(self, group_id: UUID) -> int:
        """Count the number of owners in a group, locking those owner rows
        for the rest of the current transaction.

        Use this instead of count_owners() immediately before a write whose
        correctness depends on that count not changing before the write
        commits (e.g. refusing to demote the last owner) — a plain SELECT
        followed by a later write is a check-then-act race: two concurrent
        callers can both read the same count before either writes, and both
        proceed. The row lock serializes them: a second transaction's read
        blocks until the first commits, then re-evaluates against the
        now-current data.
        """
        ...

    def delete_by_group_id(self, group_id: UUID) -> None:
        """Delete all members of a group."""
        ...

    def remove_principal_from_all_groups(self, principal_id: UUID) -> None:
        """Remove a principal from all groups it belongs to."""
        ...
