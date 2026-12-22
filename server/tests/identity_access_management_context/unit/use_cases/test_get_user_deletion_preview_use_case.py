from uuid import uuid4

import pytest

from identity_access_management_context.application.commands import GetUserDeletionPreviewCommand
from identity_access_management_context.application.use_cases import GetUserDeletionPreviewUseCase
from identity_access_management_context.domain.entities import Group, PersonalGroup, User
from identity_access_management_context.domain.exceptions import UserNotFoundError
from shared_kernel.adapters.primary.exceptions import NotAdminError
from shared_kernel.domain.entities import AuthenticatedUser

ADMIN = AuthenticatedUser(user_id=uuid4(), roles=["admin"])


@pytest.fixture
def use_case(
    user_repository, group_repository, group_member_repository, group_usage_gateway, group_password_count_gateway
):
    return GetUserDeletionPreviewUseCase(
        user_repository, group_repository, group_member_repository, group_usage_gateway, group_password_count_gateway
    )


@pytest.fixture
def leaver(user_repository, group_repository, group_member_repository):
    user_id, personal_group_id = uuid4(), uuid4()
    user_repository.save(User(id=user_id, username="leaver", email="leaver@example.com", name="Leaver"))
    group_repository.save_personal_group(PersonalGroup(id=personal_group_id, name="Personal", principal_id=user_id))
    group_member_repository.add_member(personal_group_id, user_id, is_owner=True)
    return user_id, personal_group_id


def _team(group_repository, group_member_repository, owner_id, name, *, co_owner=False):
    group_id = uuid4()
    group_repository.save_group(Group(id=group_id, name=name, is_personal=False))
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    if co_owner:
        group_member_repository.add_member(group_id, uuid4(), is_owner=True)
    return group_id


def test_given_a_user_when_previewing_their_deletion_then_it_counts_their_personal_passwords_and_used_orphans(
    use_case,
    leaver,
    group_repository,
    group_member_repository,
    group_usage_gateway,
    group_password_count_gateway,
):
    user_id, personal_group_id = leaver
    payroll = _team(group_repository, group_member_repository, user_id, "Payroll")
    finance = _team(group_repository, group_member_repository, user_id, "Finance")
    co_owned = _team(group_repository, group_member_repository, user_id, "Shared", co_owner=True)
    _team(group_repository, group_member_repository, user_id, "Empty")
    for group_id in (payroll, finance, co_owned):
        group_usage_gateway._set_usage_to_group(group_id)
    group_password_count_gateway.set_counts(personal_group_id, owned=4, shared=1)
    group_password_count_gateway.set_counts(payroll, owned=3, shared=2)
    group_password_count_gateway.set_counts(finance, owned=0, shared=5)

    preview = use_case.execute(GetUserDeletionPreviewCommand(requesting_user=ADMIN, user_id=user_id))

    assert preview.personal_password_count == 4
    assert [(group.name, group.owned_password_count, group.shared_password_count) for group in preview.groups] == [
        ("Finance", 0, 5),
        ("Payroll", 3, 2),
    ]
    assert {group.id for group in preview.groups} == {payroll, finance}


def test_given_a_user_without_personal_group_when_previewing_their_deletion_then_nothing_is_counted(
    use_case, user_repository
):
    user_id = uuid4()
    user_repository.save(User(id=user_id, username="bare", email="bare@example.com", name="Bare"))

    preview = use_case.execute(GetUserDeletionPreviewCommand(requesting_user=ADMIN, user_id=user_id))

    assert (preview.personal_password_count, preview.groups) == (0, [])


def test_given_a_non_admin_when_previewing_a_deletion_then_it_is_refused(use_case, leaver):
    with pytest.raises(NotAdminError):
        use_case.execute(
            GetUserDeletionPreviewCommand(requesting_user=AuthenticatedUser(uuid4(), []), user_id=leaver[0])
        )


def test_given_an_unknown_user_when_previewing_their_deletion_then_it_is_not_found(use_case):
    with pytest.raises(UserNotFoundError):
        use_case.execute(GetUserDeletionPreviewCommand(requesting_user=ADMIN, user_id=uuid4()))
