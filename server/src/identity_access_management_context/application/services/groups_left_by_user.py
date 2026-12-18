from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from identity_access_management_context.application.gateways import GroupMemberRepository, GroupRepository
from identity_access_management_context.domain.entities import Group


@dataclass(frozen=True)
class GroupsLeftByUser:
    """The shared groups a user belongs to, split by what their departure does to each."""

    used_orphans: list[Group]
    """Solely owned and still holding passwords: they need a new owner or an explicit deletion."""
    unused_orphans: list[Group]
    """Solely owned and empty: they go with their owner."""
    surviving: list[Group]


def groups_left_by_user(
    user_id: UUID,
    group_repository: GroupRepository,
    group_member_repository: GroupMemberRepository,
    is_group_used: Callable[[UUID], bool],
) -> GroupsLeftByUser:
    used_orphans: list[Group] = []
    unused_orphans: list[Group] = []
    surviving: list[Group] = []
    for group in group_repository.get_all():
        if group.is_personal or not group_member_repository.is_member(group.id, user_id):
            continue
        if not (
            group_member_repository.is_owner(group.id, user_id) and group_member_repository.count_owners(group.id) == 1
        ):
            surviving.append(group)
        elif is_group_used(group.id):
            used_orphans.append(group)
        else:
            unused_orphans.append(group)
    used_orphans.sort(key=lambda group: group.name)
    return GroupsLeftByUser(used_orphans=used_orphans, unused_orphans=unused_orphans, surviving=surviving)
