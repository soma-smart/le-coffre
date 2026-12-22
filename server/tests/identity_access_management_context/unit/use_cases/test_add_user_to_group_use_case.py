from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import (
    AddUserToGroupCommand,
)
from identity_access_management_context.application.use_cases import (
    AddUserToGroupUseCase,
)
from identity_access_management_context.domain.entities import Group, ServiceAccount, User
from identity_access_management_context.domain.events import UserAddedToGroupEvent
from identity_access_management_context.domain.exceptions import (
    CannotModifyPersonalGroupException,
    GroupNotFoundException,
    UserNotFoundException,
    UserNotOwnerOfGroupException,
)
from tests.fakes.fake_domain_event_publisher import FakeDomainEventPublisher

from ..fakes import FakeGroupMemberRepository, FakeGroupRepository, FakeUserRepository


@pytest.fixture
def use_case(
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher,
    group_event_repository,
    one_time_link_revocation_gateway,
):
    return AddUserToGroupUseCase(
        user_repository=user_repository,
        group_repository=group_repository,
        group_member_repository=group_member_repository,
        event_publisher=event_publisher,
        group_event_repository=group_event_repository,
        one_time_link_revocation_gateway=one_time_link_revocation_gateway,
    )


def test_given_owner_when_adding_user_to_group_then_user_is_added_as_member(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    new_user_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    new_user = User(
        id=new_user_id,
        username="newuser",
        email="newuser@example.com",
        name="New User",
    )
    user_repository.save(owner)
    user_repository.save(new_user)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = AddUserToGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=new_user_id,
    )

    use_case.execute(command)

    assert group_member_repository.is_member(group_id, new_user_id)
    assert not group_member_repository.is_owner(group_id, new_user_id)


def test_given_non_owner_when_adding_user_to_group_then_raise_user_not_owner_exception(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    non_owner_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    group_id = UUID("323e4567-e89b-12d3-a456-426614174002")
    new_user_id = UUID("423e4567-e89b-12d3-a456-426614174003")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    non_owner = User(
        id=non_owner_id,
        username="nonowner",
        email="nonowner@example.com",
        name="Non Owner User",
    )
    new_user = User(
        id=new_user_id,
        username="newuser",
        email="newuser@example.com",
        name="New User",
    )
    user_repository.save(owner)
    user_repository.save(non_owner)
    user_repository.save(new_user)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = AddUserToGroupCommand(
        requester_id=non_owner_id,
        group_id=group_id,
        user_id=new_user_id,
    )

    with pytest.raises(UserNotOwnerOfGroupException):
        use_case.execute(command)


def test_given_group_not_found_when_adding_user_then_raise_group_not_found_exception(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
):
    requester_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    nonexistent_group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    user_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    requester = User(
        id=requester_id,
        username="requester",
        email="requester@example.com",
        name="Requester User",
    )
    user = User(
        id=user_id,
        username="user",
        email="user@example.com",
        name="User",
    )
    user_repository.save(requester)
    user_repository.save(user)

    command = AddUserToGroupCommand(
        requester_id=requester_id,
        group_id=nonexistent_group_id,
        user_id=user_id,
    )

    with pytest.raises(GroupNotFoundException):
        use_case.execute(command)


def test_given_user_not_found_when_adding_to_group_then_raise_user_not_found_exception(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    nonexistent_user_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    user_repository.save(owner)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = AddUserToGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=nonexistent_user_id,
    )

    with pytest.raises(UserNotFoundException):
        use_case.execute(command)


def test_given_personal_group_when_adding_user_then_raise_cannot_modify_personal_group_exception(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    new_user_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    new_user = User(
        id=new_user_id,
        username="newuser",
        email="newuser@example.com",
        name="New User",
    )
    user_repository.save(owner)
    user_repository.save(new_user)

    personal_group = Group(id=group_id, name="Owner's Personal Group", is_personal=True)
    group_repository.save_group(personal_group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = AddUserToGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=new_user_id,
    )

    with pytest.raises(CannotModifyPersonalGroupException):
        use_case.execute(command)


def test_given_user_already_member_when_adding_then_do_nothing(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    existing_member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    existing_member = User(
        id=existing_member_id,
        username="member",
        email="member@example.com",
        name="Member User",
    )
    user_repository.save(owner)
    user_repository.save(existing_member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, existing_member_id, is_owner=False)

    command = AddUserToGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=existing_member_id,
    )

    use_case.execute(command)

    assert group_member_repository.is_member(group_id, existing_member_id)
    assert not group_member_repository.is_owner(group_id, existing_member_id)


def test_given_owner_when_adding_user_to_group_then_should_publish_user_added_to_group_event(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher: FakeDomainEventPublisher,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    new_user_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(id=owner_id, username="owner", email="owner@example.com", name="Owner User")
    new_user = User(id=new_user_id, username="newuser", email="newuser@example.com", name="New User")
    user_repository.save(owner)
    user_repository.save(new_user)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = AddUserToGroupCommand(requester_id=owner_id, group_id=group_id, user_id=new_user_id)
    use_case.execute(command)

    events = event_publisher.get_published_events_of_type(UserAddedToGroupEvent)
    assert len(events) == 1
    assert events[0].group_id == group_id
    assert events[0].user_id == new_user_id
    assert events[0].added_by_user_id == owner_id


def test_given_owner_when_adding_user_to_group_then_should_store_user_added_to_group_event(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    group_event_repository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    new_user_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(id=owner_id, username="owner", email="owner@example.com", name="Owner User")
    new_user = User(id=new_user_id, username="newuser", email="newuser@example.com", name="New User")
    user_repository.save(owner)
    user_repository.save(new_user)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = AddUserToGroupCommand(requester_id=owner_id, group_id=group_id, user_id=new_user_id)
    use_case.execute(command)

    assert len(group_event_repository.events) == 1
    stored = group_event_repository.events[0]
    assert stored["event_type"] == "UserAddedToGroupEvent"
    assert stored["actor_principal_id"] == owner_id


def test_given_a_service_account_when_adding_it_to_a_group_then_it_is_refused(
    use_case: AddUserToGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    service_account_repository,
):
    """Membership is named for any principal, but a service account must not gain member rights."""
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    user_repository.save(User(id=owner_id, username="owner", email="owner@example.com", name="Owner User"))
    group_repository.save_group(Group(id=group_id, name="Development Team", is_personal=False))
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    account = ServiceAccount.create(group_id=uuid4(), name="nightly-backup")
    service_account_repository.create([account])

    with pytest.raises(UserNotFoundException):
        use_case.execute(AddUserToGroupCommand(requester_id=owner_id, group_id=group_id, user_id=account.id))

    assert not group_member_repository.is_member(group_id, account.id)


def _team_with_owner_and_newcomer(user_repository, group_repository, group_member_repository):
    owner = User(id=uuid4(), username="owner", email="owner@example.com", name="Owner")
    newcomer = User(id=uuid4(), username="newcomer", email="newcomer@example.com", name="Newcomer")
    user_repository.save(owner)
    user_repository.save(newcomer)
    group = Group(id=uuid4(), name="Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group.id, owner.id, is_owner=True)
    return AddUserToGroupCommand(requester_id=owner.id, group_id=group.id, user_id=newcomer.id)


def test_given_a_newcomer_when_adding_them_then_their_dead_links_are_revoked_before_they_join(
    use_case,
    user_repository,
    group_repository,
    group_member_repository,
    one_time_link_revocation_gateway,
    monkeypatch,
):
    """Joining may give back access to a password; a link that died with that access must stay dead."""
    command = _team_with_owner_and_newcomer(user_repository, group_repository, group_member_repository)
    member_when_revoked = []
    revoke = one_time_link_revocation_gateway.revoke_unreadable_for_user

    def spy(user_id):
        member_when_revoked.append(group_member_repository.is_member(command.group_id, user_id))
        return revoke(user_id)

    monkeypatch.setattr(one_time_link_revocation_gateway, "revoke_unreadable_for_user", spy)

    use_case.execute(command)

    assert one_time_link_revocation_gateway.unreadable_revoked_for == [command.user_id]
    assert member_when_revoked == [False]


def test_given_the_link_revocation_fails_when_adding_a_newcomer_then_they_still_join(
    use_case, user_repository, group_repository, group_member_repository, one_time_link_revocation_gateway, monkeypatch
):
    command = _team_with_owner_and_newcomer(user_repository, group_repository, group_member_repository)

    def unavailable(user_id):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(one_time_link_revocation_gateway, "revoke_unreadable_for_user", unavailable)

    use_case.execute(command)

    assert group_member_repository.is_member(command.group_id, command.user_id)
