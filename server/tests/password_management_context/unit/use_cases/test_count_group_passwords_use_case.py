from uuid import uuid4

import pytest

from password_management_context.application.commands import CountGroupPasswordsCommand
from password_management_context.application.use_cases import CountGroupPasswordsUseCase
from password_management_context.domain.value_objects import PasswordPermission


@pytest.fixture
def use_case(password_permissions_repository):
    return CountGroupPasswordsUseCase(password_permissions_repository)


def test_given_a_group_owning_and_receiving_passwords_when_counting_then_both_kinds_are_counted(
    use_case: CountGroupPasswordsUseCase, password_permissions_repository
):
    group_id, other_group_id = uuid4(), uuid4()
    for _ in range(2):
        password_permissions_repository.set_owner(group_id, uuid4())
    shared_id = uuid4()
    password_permissions_repository.set_owner(other_group_id, shared_id)
    password_permissions_repository.grant_access(group_id, shared_id, PasswordPermission.READ)

    counts = use_case.execute(CountGroupPasswordsCommand(group_id=group_id))

    assert (counts.owned, counts.shared) == (2, 1)


def test_given_a_group_without_passwords_when_counting_then_both_counts_are_zero(use_case: CountGroupPasswordsUseCase):
    counts = use_case.execute(CountGroupPasswordsCommand(group_id=uuid4()))

    assert (counts.owned, counts.shared) == (0, 0)
