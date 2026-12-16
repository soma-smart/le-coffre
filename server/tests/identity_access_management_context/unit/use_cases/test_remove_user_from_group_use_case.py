from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import (
    RemoveUserFromGroupCommand,
)
from identity_access_management_context.application.use_cases import (
    RemoveUserFromGroupUseCase,
)
from identity_access_management_context.domain.entities import Group, ServiceAccount, User
from identity_access_management_context.domain.events import (
    ServiceAccountCreatedEvent,
    ServiceAccountIssuerLeftGroupEvent,
    ServiceAccountTokenRotatedEvent,
    UserRemovedFromGroupEvent,
)
from identity_access_management_context.domain.exceptions import (
    CannotModifyPersonalGroupException,
    CannotRemoveLastOwnerException,
    CannotRemoveOwnerException,
    GroupNotFoundException,
    UserNotMemberOfGroupException,
    UserNotOwnerOfGroupException,
)
from tests.fakes.fake_domain_event_publisher import FakeDomainEventPublisher

from ..fakes import (
    FakeGroupMemberRepository,
    FakeGroupRepository,
    FakeOneTimeLinkRevocationGateway,
    FakeUserRepository,
)

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def use_case(
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher,
    group_event_repository,
    one_time_link_revocation_gateway: FakeOneTimeLinkRevocationGateway,
    service_account_departure_notice_service,
):
    return RemoveUserFromGroupUseCase(
        user_repository=user_repository,
        group_repository=group_repository,
        group_member_repository=group_member_repository,
        event_publisher=event_publisher,
        group_event_repository=group_event_repository,
        one_time_link_revocation_gateway=one_time_link_revocation_gateway,
        service_account_departure_notice_service=service_account_departure_notice_service,
    )


def test_given_owner_when_removing_member_then_member_is_removed(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    member = User(
        id=member_id,
        username="member",
        email="member@example.com",
        name="Member User",
    )
    user_repository.save(owner)
    user_repository.save(member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)

    command = RemoveUserFromGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=member_id,
    )

    use_case.execute(command)

    assert not group_member_repository.is_member(group_id, member_id)


def test_given_member_when_leaving_group_then_member_is_removed(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher: FakeDomainEventPublisher,
    group_event_repository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    member = User(
        id=member_id,
        username="member",
        email="member@example.com",
        name="Member User",
    )
    user_repository.save(owner)
    user_repository.save(member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)

    command = RemoveUserFromGroupCommand(
        requester_id=member_id,
        group_id=group_id,
        user_id=member_id,
    )

    use_case.execute(command)

    assert not group_member_repository.is_member(group_id, member_id)

    # The recorded actor is the leaving member, not an owner.
    events = event_publisher.get_published_events_of_type(UserRemovedFromGroupEvent)
    assert len(events) == 1
    assert events[0].user_id == member_id
    assert events[0].removed_by_user_id == member_id

    assert len(group_event_repository.events) == 1
    assert group_event_repository.events[0]["actor_principal_id"] == member_id


def test_given_non_member_when_leaving_group_then_raise_user_not_member_exception(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    """Self-removal skips the ownership check: it fails as not-a-member, not as not-owner."""
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    non_member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(id=owner_id, username="owner", email="owner@example.com", name="Owner User")
    non_member = User(id=non_member_id, username="nonmember", email="nonmember@example.com", name="Non Member User")
    user_repository.save(owner)
    user_repository.save(non_member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = RemoveUserFromGroupCommand(
        requester_id=non_member_id,
        group_id=group_id,
        user_id=non_member_id,
    )

    with pytest.raises(UserNotMemberOfGroupException):
        use_case.execute(command)


def test_given_personal_group_when_member_leaves_then_raise_cannot_modify_personal_group_exception(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")

    owner = User(id=owner_id, username="owner", email="owner@example.com", name="Owner User")
    user_repository.save(owner)

    personal_group = Group(id=group_id, name="Owner's Personal Group", is_personal=True)
    group_repository.save_group(personal_group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = RemoveUserFromGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=owner_id,
    )

    with pytest.raises(CannotModifyPersonalGroupException):
        use_case.execute(command)


def test_given_non_owner_when_removing_member_then_raise_user_not_owner_exception(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    non_owner_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    group_id = UUID("323e4567-e89b-12d3-a456-426614174002")
    member_id = UUID("423e4567-e89b-12d3-a456-426614174003")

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
    member = User(
        id=member_id,
        username="member",
        email="member@example.com",
        name="Member User",
    )
    user_repository.save(owner)
    user_repository.save(non_owner)
    user_repository.save(member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)

    command = RemoveUserFromGroupCommand(
        requester_id=non_owner_id,
        group_id=group_id,
        user_id=member_id,
    )

    with pytest.raises(UserNotOwnerOfGroupException):
        use_case.execute(command)


def test_given_group_not_found_when_removing_member_then_raise_group_not_found_exception(
    use_case: RemoveUserFromGroupUseCase,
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
    user_repository.save(requester)

    command = RemoveUserFromGroupCommand(
        requester_id=requester_id,
        group_id=nonexistent_group_id,
        user_id=user_id,
    )

    with pytest.raises(GroupNotFoundException):
        use_case.execute(command)


def test_given_user_not_member_when_removing_then_raise_user_not_member_exception(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    non_member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    non_member = User(
        id=non_member_id,
        username="nonmember",
        email="nonmember@example.com",
        name="Non Member User",
    )
    user_repository.save(owner)
    user_repository.save(non_member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)

    command = RemoveUserFromGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=non_member_id,
    )

    with pytest.raises(UserNotMemberOfGroupException):
        use_case.execute(command)


def test_given_personal_group_when_removing_user_then_raise_cannot_modify_personal_group_exception(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(
        id=owner_id,
        username="owner",
        email="owner@example.com",
        name="Owner User",
    )
    member = User(
        id=member_id,
        username="member",
        email="member@example.com",
        name="Member User",
    )
    user_repository.save(owner)
    user_repository.save(member)

    personal_group = Group(id=group_id, name="Owner's Personal Group", is_personal=True)
    group_repository.save_group(personal_group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)

    command = RemoveUserFromGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=member_id,
    )

    with pytest.raises(CannotModifyPersonalGroupException):
        use_case.execute(command)


def test_given_owner_removing_another_owner_when_removing_then_raise_cannot_remove_owner_exception(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    other_owner_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    user_repository.save(User(id=owner_id, username="owner", email="owner@example.com", name="Owner User"))
    user_repository.save(User(id=other_owner_id, username="other", email="other@example.com", name="Other Owner"))

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, other_owner_id, is_owner=True)

    command = RemoveUserFromGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=other_owner_id,
    )

    with pytest.raises(CannotRemoveOwnerException):
        use_case.execute(command)

    assert group_member_repository.is_owner(group_id, other_owner_id)


def test_given_last_owner_when_leaving_group_then_raise_cannot_remove_last_owner_exception(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    user_repository.save(User(id=owner_id, username="owner", email="owner@example.com", name="Owner User"))
    user_repository.save(User(id=member_id, username="member", email="member@example.com", name="Member User"))

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)

    command = RemoveUserFromGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=owner_id,
    )

    with pytest.raises(CannotRemoveLastOwnerException):
        use_case.execute(command)

    assert group_member_repository.is_owner(group_id, owner_id)


def test_given_owner_with_co_owner_when_leaving_group_then_owner_is_removed(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher: FakeDomainEventPublisher,
    group_event_repository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    co_owner_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    user_repository.save(User(id=owner_id, username="owner", email="owner@example.com", name="Owner User"))
    user_repository.save(User(id=co_owner_id, username="co", email="co@example.com", name="Co Owner"))

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, co_owner_id, is_owner=True)

    command = RemoveUserFromGroupCommand(
        requester_id=owner_id,
        group_id=group_id,
        user_id=owner_id,
    )

    use_case.execute(command)

    assert not group_member_repository.is_member(group_id, owner_id)
    assert group_member_repository.is_owner(group_id, co_owner_id)

    events = event_publisher.get_published_events_of_type(UserRemovedFromGroupEvent)
    assert len(events) == 1
    assert events[0].removed_by_user_id == owner_id
    assert group_event_repository.events[0]["actor_principal_id"] == owner_id


def test_given_owner_when_removing_member_then_should_publish_user_removed_from_group_event(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher: FakeDomainEventPublisher,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(id=owner_id, username="owner", email="owner@example.com", name="Owner User")
    member = User(id=member_id, username="member", email="member@example.com", name="Member User")
    user_repository.save(owner)
    user_repository.save(member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)

    command = RemoveUserFromGroupCommand(requester_id=owner_id, group_id=group_id, user_id=member_id)
    use_case.execute(command)

    events = event_publisher.get_published_events_of_type(UserRemovedFromGroupEvent)
    assert len(events) == 1
    assert events[0].group_id == group_id
    assert events[0].user_id == member_id
    assert events[0].removed_by_user_id == owner_id


def test_given_owner_when_removing_member_then_should_store_user_removed_from_group_event(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    group_event_repository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    owner = User(id=owner_id, username="owner", email="owner@example.com", name="Owner User")
    member = User(id=member_id, username="member", email="member@example.com", name="Member User")
    user_repository.save(owner)
    user_repository.save(member)

    group = Group(id=group_id, name="Development Team", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)

    command = RemoveUserFromGroupCommand(requester_id=owner_id, group_id=group_id, user_id=member_id)
    use_case.execute(command)

    assert len(group_event_repository.events) == 1
    stored = group_event_repository.events[0]
    assert stored["event_type"] == "UserRemovedFromGroupEvent"
    assert stored["actor_principal_id"] == owner_id


def _promote_before_conditional_delete(
    group_member_repository: FakeGroupMemberRepository, group_id: UUID, promoted_id: UUID, demoted_id: UUID | None
) -> None:
    """Interleave a concurrent promotion (and optional self-demotion) between the is_owner read and the delete."""
    original = group_member_repository.remove_non_owner_member

    def promote_then_remove(target_group_id: UUID, principal_id: UUID) -> bool:
        group_member_repository.add_member(group_id, promoted_id, is_owner=True)
        if demoted_id is not None:
            group_member_repository.add_member(group_id, demoted_id, is_owner=False)
        return original(target_group_id, principal_id)

    group_member_repository.remove_non_owner_member = promote_then_remove


def test_given_member_promoted_to_last_owner_while_leaving_then_raise_cannot_remove_last_owner_exception(
    use_case: RemoveUserFromGroupUseCase,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher: FakeDomainEventPublisher,
    group_event_repository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    group_repository.save_group(Group(id=group_id, name="Development Team", is_personal=False))
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)
    _promote_before_conditional_delete(group_member_repository, group_id, member_id, demoted_id=owner_id)

    command = RemoveUserFromGroupCommand(requester_id=member_id, group_id=group_id, user_id=member_id)

    with pytest.raises(CannotRemoveLastOwnerException):
        use_case.execute(command)

    assert group_member_repository.is_owner(group_id, member_id)
    assert event_publisher.get_published_events_of_type(UserRemovedFromGroupEvent) == []
    assert group_event_repository.events == []


def test_given_member_promoted_while_owner_removes_them_then_raise_cannot_remove_owner_exception(
    use_case: RemoveUserFromGroupUseCase,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
):
    owner_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    member_id = UUID("323e4567-e89b-12d3-a456-426614174002")

    group_repository.save_group(Group(id=group_id, name="Development Team", is_personal=False))
    group_member_repository.add_member(group_id, owner_id, is_owner=True)
    group_member_repository.add_member(group_id, member_id, is_owner=False)
    _promote_before_conditional_delete(group_member_repository, group_id, member_id, demoted_id=None)

    command = RemoveUserFromGroupCommand(requester_id=owner_id, group_id=group_id, user_id=member_id)

    with pytest.raises(CannotRemoveOwnerException):
        use_case.execute(command)

    assert group_member_repository.is_owner(group_id, member_id)


LEAVER_ID = UUID("423e4567-e89b-12d3-a456-426614174003")
STAYING_OWNER_ID = UUID("523e4567-e89b-12d3-a456-426614174004")
TEAM_ID = UUID("623e4567-e89b-12d3-a456-426614174005")


@pytest.fixture
def team(user_repository, group_repository, group_member_repository):
    """A team with two owners, the leaver among them."""
    user_repository.save(User(id=LEAVER_ID, username="leaver", email="leaver@example.com", name="Lea Ver"))
    user_repository.save(User(id=STAYING_OWNER_ID, username="stay", email="stay@example.com", name="Stay Owner"))
    group_repository.save_group(Group(id=TEAM_ID, name="Platform", is_personal=False))
    group_member_repository.add_member(TEAM_ID, LEAVER_ID, is_owner=True)
    group_member_repository.add_member(TEAM_ID, STAYING_OWNER_ID, is_owner=True)


def _issue(service_account_repository, service_account_event_repository, name, issuer_id):
    """An active account whose current token was issued by issuer_id."""
    account = ServiceAccount.create(group_id=TEAM_ID, name=name)
    service_account_repository.create([account])
    service_account_event_repository.extend(
        [
            ServiceAccountCreatedEvent(
                event_id=uuid4(),
                occurred_on=NOW,
                actor_principal_id=issuer_id,
                service_account_id=account.id,
                service_account_name=name,
                group_id=TEAM_ID,
                group_name="Platform",
            )
        ]
    )
    return account


def _notices(event_publisher):
    return event_publisher.get_published_events_of_type(ServiceAccountIssuerLeftGroupEvent)


def _leave(use_case, requester_id=LEAVER_ID):
    use_case.execute(RemoveUserFromGroupCommand(requester_id=requester_id, group_id=TEAM_ID, user_id=LEAVER_ID))


def test_given_an_owner_who_issued_tokens_when_leaving_then_the_remaining_owners_are_told(
    use_case, team, service_account_repository, service_account_event_repository, event_publisher
):
    _issue(service_account_repository, service_account_event_repository, "nightly", LEAVER_ID)
    _issue(service_account_repository, service_account_event_repository, "deploy", LEAVER_ID)
    _issue(service_account_repository, service_account_event_repository, "theirs", STAYING_OWNER_ID)

    _leave(use_case)

    (notice,) = _notices(event_publisher)
    assert notice.group_id == TEAM_ID
    assert notice.group_name == "Platform"
    assert (notice.departed_user_id, notice.departed_user_name) == (LEAVER_ID, "Lea Ver")
    assert notice.service_account_names == ("deploy", "nightly")
    assert notice.remaining_owner_ids == (STAYING_OWNER_ID,)


def test_given_a_demoted_issuer_when_an_owner_removes_them_then_the_remaining_owners_are_told(
    use_case,
    team,
    group_member_repository,
    service_account_repository,
    service_account_event_repository,
    event_publisher,
):
    _issue(service_account_repository, service_account_event_repository, "nightly", LEAVER_ID)
    group_member_repository.remove_member(TEAM_ID, LEAVER_ID)
    group_member_repository.add_member(TEAM_ID, LEAVER_ID, is_owner=False)

    _leave(use_case, requester_id=STAYING_OWNER_ID)

    (notice,) = _notices(event_publisher)
    assert notice.service_account_names == ("nightly",)


def test_given_a_token_renewed_by_someone_else_when_its_creator_leaves_then_nobody_is_told(
    use_case, team, service_account_repository, service_account_event_repository, event_publisher
):
    account = _issue(service_account_repository, service_account_event_repository, "nightly", LEAVER_ID)
    service_account_event_repository.extend(
        [
            ServiceAccountTokenRotatedEvent(
                event_id=uuid4(),
                occurred_on=NOW,
                actor_principal_id=STAYING_OWNER_ID,
                service_account_id=account.id,
                service_account_name="nightly",
                group_id=TEAM_ID,
                group_name="Platform",
            )
        ]
    )

    _leave(use_case)

    assert _notices(event_publisher) == []


def test_given_a_revoked_account_when_its_issuer_leaves_then_nobody_is_told(
    use_case, team, service_account_repository, service_account_event_repository, event_publisher
):
    account = _issue(service_account_repository, service_account_event_repository, "nightly", LEAVER_ID)
    service_account_repository.revoke([account.id], NOW)

    _leave(use_case)

    assert _notices(event_publisher) == []


def test_given_someone_who_issued_no_token_when_leaving_then_nobody_is_told(
    use_case, team, service_account_repository, service_account_event_repository, event_publisher
):
    _issue(service_account_repository, service_account_event_repository, "theirs", STAYING_OWNER_ID)

    _leave(use_case)

    assert _notices(event_publisher) == []


def test_given_the_notice_fails_when_leaving_then_the_departure_is_still_recorded_and_links_revoked(
    use_case,
    team,
    group_member_repository,
    group_event_repository,
    service_account_departure_notice_service,
    one_time_link_revocation_gateway,
):
    def fail(*args, **kwargs):
        raise RuntimeError("service account store unavailable")

    service_account_departure_notice_service.notify_departure = fail

    _leave(use_case)

    assert not group_member_repository.is_member(TEAM_ID, LEAVER_ID)
    assert [event["event_type"] for event in group_event_repository.events] == ["UserRemovedFromGroupEvent"]
    assert one_time_link_revocation_gateway.unreadable_revoked_for == [LEAVER_ID]


def test_given_a_departure_when_leaving_then_the_notice_comes_after_the_link_clean_up(
    use_case, team, service_account_departure_notice_service, one_time_link_revocation_gateway
):
    steps = []
    notify = service_account_departure_notice_service.notify_departure
    revoke = one_time_link_revocation_gateway.revoke_unreadable_for_user

    def _notify(*args, **kwargs):
        steps.append("notice")
        return notify(*args, **kwargs)

    def _revoke(user_id):
        steps.append("links")
        return revoke(user_id)

    service_account_departure_notice_service.notify_departure = _notify
    one_time_link_revocation_gateway.revoke_unreadable_for_user = _revoke

    _leave(use_case)

    assert steps == ["links", "notice"]


def test_given_a_refused_removal_when_the_target_issued_tokens_then_nobody_is_told(
    use_case, team, service_account_repository, service_account_event_repository, event_publisher
):
    _issue(service_account_repository, service_account_event_repository, "nightly", LEAVER_ID)

    with pytest.raises(CannotRemoveOwnerException):
        _leave(use_case, requester_id=STAYING_OWNER_ID)

    assert _notices(event_publisher) == []


# ── One-time links of whoever leaves ──────────────────────────────────

OWNER_ID = UUID("123e4567-e89b-12d3-a456-426614174000")
CO_OWNER_ID = UUID("423e4567-e89b-12d3-a456-426614174003")
MEMBER_ID = UUID("323e4567-e89b-12d3-a456-426614174002")


def _team(
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    co_owner: bool = False,
) -> None:
    for user_id, name in ((OWNER_ID, "owner"), (CO_OWNER_ID, "co"), (MEMBER_ID, "member")):
        user_repository.save(User(id=user_id, username=name, email=f"{name}@example.com", name=name))
    group_repository.save_group(Group(id=TEAM_ID, name="Development Team", is_personal=False))
    group_member_repository.add_member(TEAM_ID, OWNER_ID, is_owner=True)
    if co_owner:
        group_member_repository.add_member(TEAM_ID, CO_OWNER_ID, is_owner=True)
    group_member_repository.add_member(TEAM_ID, MEMBER_ID, is_owner=False)


@pytest.mark.parametrize(
    ("requester_id", "user_id"),
    [(OWNER_ID, MEMBER_ID), (MEMBER_ID, MEMBER_ID), (OWNER_ID, OWNER_ID)],
    ids=["member excluded", "member leaves", "owner leaves"],
)
def test_given_a_departure_when_removing_then_revoke_the_links_the_leaver_can_no_longer_read(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    one_time_link_revocation_gateway: FakeOneTimeLinkRevocationGateway,
    requester_id: UUID,
    user_id: UUID,
):
    _team(user_repository, group_repository, group_member_repository, co_owner=True)

    use_case.execute(RemoveUserFromGroupCommand(requester_id=requester_id, group_id=TEAM_ID, user_id=user_id))

    assert one_time_link_revocation_gateway.unreadable_revoked_for == [user_id]


def test_given_a_refused_departure_when_removing_then_revoke_no_link(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    one_time_link_revocation_gateway: FakeOneTimeLinkRevocationGateway,
):
    _team(user_repository, group_repository, group_member_repository)

    with pytest.raises(CannotRemoveLastOwnerException):
        use_case.execute(RemoveUserFromGroupCommand(requester_id=OWNER_ID, group_id=TEAM_ID, user_id=OWNER_ID))

    assert one_time_link_revocation_gateway.unreadable_revoked_for == []


def test_given_link_revocation_fails_when_removing_then_the_departure_is_still_recorded(
    use_case: RemoveUserFromGroupUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    group_event_repository,
    one_time_link_revocation_gateway: FakeOneTimeLinkRevocationGateway,
):
    """The member row is already gone: a failed clean-up must not hide that from the caller or the audit."""
    _team(user_repository, group_repository, group_member_repository)

    def fail(user_id: UUID) -> int:
        raise RuntimeError("link store unavailable")

    one_time_link_revocation_gateway.revoke_unreadable_for_user = fail  # type: ignore[method-assign]

    use_case.execute(RemoveUserFromGroupCommand(requester_id=OWNER_ID, group_id=TEAM_ID, user_id=MEMBER_ID))

    assert not group_member_repository.is_member(TEAM_ID, MEMBER_ID)
    assert [event["event_type"] for event in group_event_repository.events] == ["UserRemovedFromGroupEvent"]
