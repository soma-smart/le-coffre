from uuid import UUID, uuid4

import pytest

from password_management_context.application.commands import UnshareResourceCommand
from password_management_context.application.use_cases import UnshareAccessUseCase
from password_management_context.domain.entities.password import Password
from password_management_context.domain.exceptions import (
    CannotUnshareWithOwnerError,
    PasswordAccessDeniedError,
    PasswordNotFoundError,
    UserNotOwnerOfGroupError,
)
from password_management_context.domain.value_objects import PasswordPermission
from tests.fakes import FakeDomainEventPublisher

from ..fakes import (
    FakeGroupAccessGateway,
    FakePasswordEventRepository,
    FakePasswordPermissionsRepository,
    FakePasswordRepository,
)


@pytest.fixture()
def use_case(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    domain_event_publisher: FakeDomainEventPublisher,
    password_event_repository: FakePasswordEventRepository,
    time_gateway,
    one_time_link_sweeper,
):
    return UnshareAccessUseCase(
        password_repository,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        time_gateway,
        one_time_link_sweeper,
    )


@pytest.fixture()
def password():
    return Password(uuid4(), "toto", "encrypted_value", "default")


def test_given_owner_and_group_with_read_access_when_unsharing_access_should_revoke_access(
    use_case: UnshareAccessUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password,
):
    # Arrange: Given an owner and a group with READ access
    owner_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    owner_group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    target_group_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e6")

    password_repository.save(password)
    # Set owner group
    password_permissions_repository.set_owner(owner_group_id, password.id)
    group_access_gateway.set_group_owner(owner_group_id, owner_id)
    # Grant READ to target group
    password_permissions_repository.grant_access(target_group_id, password.id, PasswordPermission.READ)
    group_access_gateway.set_group_owner(target_group_id, UUID("9d742e0e-bb76-4728-83ef-8d546d7c62e7"))

    # Act: When owner unshares from the group
    use_case.execute(UnshareResourceCommand(owner_id, target_group_id, password.id))

    # Assert: Then the group should no longer have READ access
    assert not password_permissions_repository.has_access_ignoring_expiry(
        target_group_id, password.id, PasswordPermission.READ
    )


def test_given_non_owner_when_unsharing_access_should_raise_access_denied_error(
    use_case: UnshareAccessUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password,
):
    # Arrange: Given a non-owner trying to unshare
    not_owner_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    target_group_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e6")

    password_repository.save(password)
    # Grant READ to target group but no owner set
    password_permissions_repository.grant_access(target_group_id, password.id, PasswordPermission.READ)
    group_access_gateway.set_group_owner(target_group_id, UUID("9d742e0e-bb76-4728-83ef-8d546d7c62e7"))

    # Act & Assert: When non-owner tries to unshare, should fail
    with pytest.raises(PasswordAccessDeniedError):
        use_case.execute(UnshareResourceCommand(not_owner_id, target_group_id, password.id))


def test_given_owner_group_when_unsharing_from_owner_group_should_raise_cannot_unshare_error(
    use_case: UnshareAccessUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password,
):
    # Arrange: Test that we cannot unshare from the owner group
    first_owner_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    first_owner_group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    # In pure group model, there's only one owner group
    # This test tries to unshare from the owner group itself

    password_repository.save(password)
    password_permissions_repository.set_owner(first_owner_group_id, password.id)
    group_access_gateway.set_group_owner(first_owner_group_id, first_owner_id)

    # Act: When owner tries to unshare from the owner group itself
    with pytest.raises(CannotUnshareWithOwnerError):
        use_case.execute(UnshareResourceCommand(first_owner_id, first_owner_group_id, password.id))


def test_given_password_not_exists_when_unsharing_access_should_raise_password_not_found_error(
    use_case: UnshareAccessUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
):
    # Arrange: Given an owner and a user with READ access
    owner_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e7")
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e6")

    password_permissions_repository.set_owner(owner_id, password_id)
    password_permissions_repository.grant_access(user_id, password_id, PasswordPermission.READ)

    # Act: When owner unshares the resource
    with pytest.raises(PasswordNotFoundError):
        use_case.execute(UnshareResourceCommand(owner_id, user_id, password_id))


PASSWORD_OWNER_ID = UUID("00000000-0000-0000-0000-00000000a001")
RECIPIENT_ID = UUID("00000000-0000-0000-0000-00000000a002")
RECIPIENT_MEMBER_ID = UUID("00000000-0000-0000-0000-00000000a003")
STRANGER_ID = UUID("00000000-0000-0000-0000-00000000a004")
OWNER_GROUP_ID = UUID("00000000-0000-0000-0000-00000000b001")
RECIPIENT_GROUP_ID = UUID("00000000-0000-0000-0000-00000000b002")
STRANGER_GROUP_ID = UUID("00000000-0000-0000-0000-00000000b003")


@pytest.fixture()
def incoming_share(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password,
):
    """A password owned by another group and shared with the recipient's group."""
    password_repository.save(password)
    password_permissions_repository.set_owner(OWNER_GROUP_ID, password.id)
    group_access_gateway.set_group_owner(OWNER_GROUP_ID, PASSWORD_OWNER_ID)
    password_permissions_repository.grant_access(RECIPIENT_GROUP_ID, password.id, PasswordPermission.READ)
    group_access_gateway.set_group_owner(RECIPIENT_GROUP_ID, RECIPIENT_ID)
    group_access_gateway.add_group_member(RECIPIENT_GROUP_ID, RECIPIENT_MEMBER_ID)
    group_access_gateway.set_group_owner(STRANGER_GROUP_ID, STRANGER_ID)
    return password


def test_given_an_incoming_share_when_an_owner_of_the_recipient_group_removes_it_then_the_access_is_gone(
    use_case: UnshareAccessUseCase,
    password_permissions_repository: FakePasswordPermissionsRepository,
    password_event_repository: FakePasswordEventRepository,
    incoming_share,
):
    use_case.execute(UnshareResourceCommand(RECIPIENT_ID, RECIPIENT_GROUP_ID, incoming_share.id))

    assert not password_permissions_repository.has_access_ignoring_expiry(
        RECIPIENT_GROUP_ID, incoming_share.id, PasswordPermission.READ
    )
    (event,) = [e for e in password_event_repository.events if e["event_type"] == "PasswordUnsharedEvent"]
    assert event["actor_principal_id"] == RECIPIENT_ID


def test_given_an_incoming_share_when_a_plain_member_of_the_recipient_group_removes_it_then_it_is_refused(
    use_case: UnshareAccessUseCase,
    password_permissions_repository: FakePasswordPermissionsRepository,
    incoming_share,
):
    with pytest.raises(UserNotOwnerOfGroupError):
        use_case.execute(UnshareResourceCommand(RECIPIENT_MEMBER_ID, RECIPIENT_GROUP_ID, incoming_share.id))

    assert password_permissions_repository.has_access_ignoring_expiry(
        RECIPIENT_GROUP_ID, incoming_share.id, PasswordPermission.READ
    )


def test_given_an_incoming_share_when_the_owner_of_an_unrelated_group_removes_it_then_it_is_refused(
    use_case: UnshareAccessUseCase,
    password_permissions_repository: FakePasswordPermissionsRepository,
    incoming_share,
):
    with pytest.raises(UserNotOwnerOfGroupError):
        use_case.execute(UnshareResourceCommand(STRANGER_ID, RECIPIENT_GROUP_ID, incoming_share.id))

    assert password_permissions_repository.has_access_ignoring_expiry(
        RECIPIENT_GROUP_ID, incoming_share.id, PasswordPermission.READ
    )


def test_given_an_incoming_share_when_the_password_owner_removes_it_then_the_access_is_gone(
    use_case: UnshareAccessUseCase,
    password_permissions_repository: FakePasswordPermissionsRepository,
    incoming_share,
):
    use_case.execute(UnshareResourceCommand(PASSWORD_OWNER_ID, RECIPIENT_GROUP_ID, incoming_share.id))

    assert not password_permissions_repository.has_access_ignoring_expiry(
        RECIPIENT_GROUP_ID, incoming_share.id, PasswordPermission.READ
    )


def test_given_no_share_to_their_group_when_a_group_owner_removes_one_then_it_is_refused_and_nothing_is_recorded(
    use_case: UnshareAccessUseCase,
    password_event_repository: FakePasswordEventRepository,
    incoming_share,
):
    with pytest.raises(UserNotOwnerOfGroupError):
        use_case.execute(UnshareResourceCommand(STRANGER_ID, STRANGER_GROUP_ID, incoming_share.id))

    assert password_event_repository.events == []
