from datetime import datetime
from uuid import UUID

import pytest

from password_management_context.application.commands import (
    ListPasswordEventsCommand,
)
from password_management_context.application.responses import EventActor
from password_management_context.application.use_cases import (
    ListPasswordEventsUseCase,
)
from password_management_context.domain.entities import Password
from password_management_context.domain.exceptions import (
    PasswordAccessDeniedError,
    PasswordEncryptionUnavailableError,
    PasswordNotFoundError,
)
from password_management_context.domain.value_objects import PasswordPermission
from shared_kernel.domain.entities import AuthenticatedUser
from tests.shared_kernel.fakes.fake_time_gateway import FakeTimeGateway

from ..fakes import (
    FakeGroupAccessGateway,
    FakePasswordEventRepository,
    FakePasswordPermissionsRepository,
    FakePasswordRepository,
    FakePasswordVaultAccessGateway,
    FakeUserInfoGateway,
)

ADMIN_USER = AuthenticatedUser(user_id=UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5"), roles=["admin"])

REGULAR_USER = AuthenticatedUser(user_id=UUID("9a742e0e-bb76-4728-83ef-8d546d7c62e5"), roles=[])


@pytest.fixture
def user_info_gateway():
    return FakeUserInfoGateway()


@pytest.fixture
def use_case(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository: FakePasswordEventRepository,
    password_vault_access_gateway: FakePasswordVaultAccessGateway,
    user_info_gateway: FakeUserInfoGateway,
    time_gateway: FakeTimeGateway,
):
    return ListPasswordEventsUseCase(
        password_repository,
        password_permissions_repository,
        group_access_gateway,
        password_event_repository,
        password_vault_access_gateway,
        user_info_gateway,
        time_gateway,
    )


def test_should_return_events_when_admin_user(
    use_case: ListPasswordEventsUseCase,
    password_repository: FakePasswordRepository,
    password_event_repository: FakePasswordEventRepository,
):
    # Arrange - admin has NO group access, but should still see events
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")

    password = Password(
        id=password_id,
        name="Gmail",
        encrypted_value="encrypted(secret)",
        folder="default",
    )
    password_repository.save(password)

    # Add some events
    event1_id = UUID("a1111111-1111-1111-1111-111111111111")
    event2_id = UUID("b2222222-2222-2222-2222-222222222222")
    occurred_on1 = datetime(2026, 2, 6, 10, 0, 0)
    occurred_on2 = datetime(2026, 2, 6, 11, 0, 0)

    password_event_repository.append_event(
        event_id=event1_id,
        event_type="password.created",
        occurred_on=occurred_on1,
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={"title": "Gmail", "folder_id": None},
    )
    password_event_repository.append_event(
        event_id=event2_id,
        event_type="password.updated",
        occurred_on=occurred_on2,
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={"title": "Gmail Account", "folder_id": None},
    )

    # Act
    command = ListPasswordEventsCommand(
        password_id=password_id,
        requesting_user=ADMIN_USER,
    )
    response = use_case.execute(command)

    # Assert
    assert len(response.events) == 2
    # Events should be ordered by occurred_on desc (most recent first)
    assert response.events[0].event_id == str(event2_id)
    assert response.events[0].event_type == "password.updated"
    assert response.events[0].occurred_on == occurred_on2.isoformat()
    assert response.events[1].event_id == str(event1_id)
    assert response.events[1].event_type == "password.created"


def test_should_return_events_when_owner_has_group_access(
    use_case: ListPasswordEventsUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository: FakePasswordEventRepository,
):
    # Arrange
    group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")

    password_repository.save(
        Password(
            id=password_id,
            name="Gmail",
            encrypted_value="encrypted(secret)",
            folder="default",
        )
    )
    password_permissions_repository.grant_access(group_id, password_id, PasswordPermission.READ)
    group_access_gateway.set_group_owner(group_id, REGULAR_USER.user_id)

    password_event_repository.append_event(
        event_id=UUID("a1111111-1111-1111-1111-111111111111"),
        event_type="password.created",
        occurred_on=datetime(2026, 2, 6, 10, 0, 0),
        password_id=password_id,
        actor_principal_id=REGULAR_USER.user_id,
        event_data={},
    )

    command = ListPasswordEventsCommand(
        password_id=password_id,
        requesting_user=REGULAR_USER,
    )
    response = use_case.execute(command)

    assert len(response.events) == 1
    assert response.events[0].event_type == "password.created"


def test_should_filter_events_by_event_types_when_specified(
    use_case: ListPasswordEventsUseCase,
    password_repository: FakePasswordRepository,
    password_event_repository: FakePasswordEventRepository,
):
    # Arrange
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")

    password_repository.save(
        Password(
            id=password_id,
            name="Gmail",
            encrypted_value="encrypted(secret)",
            folder="default",
        )
    )

    # Add multiple event types
    password_event_repository.append_event(
        event_id=UUID("a1111111-1111-1111-1111-111111111111"),
        event_type="password.created",
        occurred_on=datetime(2026, 2, 6, 10, 0, 0),
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={},
    )
    password_event_repository.append_event(
        event_id=UUID("b2222222-2222-2222-2222-222222222222"),
        event_type="password.accessed",
        occurred_on=datetime(2026, 2, 6, 11, 0, 0),
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={},
    )
    password_event_repository.append_event(
        event_id=UUID("c3333333-3333-3333-3333-333333333333"),
        event_type="password.updated",
        occurred_on=datetime(2026, 2, 6, 12, 0, 0),
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={},
    )

    # Act - Filter only accessed events
    command = ListPasswordEventsCommand(
        password_id=password_id,
        requesting_user=ADMIN_USER,
        event_types=["password.accessed"],
    )
    response = use_case.execute(command)

    # Assert
    assert len(response.events) == 1
    assert response.events[0].event_type == "password.accessed"


def test_should_filter_events_by_date_range_when_specified(
    use_case: ListPasswordEventsUseCase,
    password_repository: FakePasswordRepository,
    password_event_repository: FakePasswordEventRepository,
):
    # Arrange
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")

    password_repository.save(
        Password(
            id=password_id,
            name="Gmail",
            encrypted_value="encrypted(secret)",
            folder="default",
        )
    )

    # Add events at different times
    password_event_repository.append_event(
        event_id=UUID("a1111111-1111-1111-1111-111111111111"),
        event_type="password.created",
        occurred_on=datetime(2026, 2, 1, 10, 0, 0),
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={},
    )
    password_event_repository.append_event(
        event_id=UUID("b2222222-2222-2222-2222-222222222222"),
        event_type="password.accessed",
        occurred_on=datetime(2026, 2, 5, 11, 0, 0),
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={},
    )
    password_event_repository.append_event(
        event_id=UUID("c3333333-3333-3333-3333-333333333333"),
        event_type="password.updated",
        occurred_on=datetime(2026, 2, 10, 12, 0, 0),
        password_id=password_id,
        actor_principal_id=ADMIN_USER.user_id,
        event_data={},
    )

    # Act - Filter events between Feb 4 and Feb 7
    command = ListPasswordEventsCommand(
        password_id=password_id,
        requesting_user=ADMIN_USER,
        start_date=datetime(2026, 2, 4, 0, 0, 0),
        end_date=datetime(2026, 2, 7, 23, 59, 59),
    )
    response = use_case.execute(command)

    # Assert
    assert len(response.events) == 1
    assert response.events[0].event_type == "password.accessed"


def test_should_raise_error_when_password_not_found(
    use_case: ListPasswordEventsUseCase,
):
    # Act & Assert
    with pytest.raises(PasswordNotFoundError):
        command = ListPasswordEventsCommand(
            password_id=UUID("00000000-0000-0000-0000-000000000000"),
            requesting_user=ADMIN_USER,
        )
        use_case.execute(command)


def test_given_non_admin_user_when_listing_events_should_raise_not_admin_error(
    use_case: ListPasswordEventsUseCase,
    password_repository: FakePasswordRepository,
):
    # Arrange - regular user with no group access
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")
    password_repository.save(
        Password(
            id=password_id,
            name="Gmail",
            encrypted_value="encrypted(secret)",
            folder="default",
        )
    )

    # Act & Assert
    with pytest.raises(PasswordAccessDeniedError):
        command = ListPasswordEventsCommand(
            password_id=password_id,
            requesting_user=REGULAR_USER,
        )
        use_case.execute(command)


def test_given_locked_vault_when_listing_password_events_should_raise_encryption_unavailable_error(
    use_case: ListPasswordEventsUseCase,
    password_repository: FakePasswordRepository,
    password_vault_access_gateway: FakePasswordVaultAccessGateway,
):
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")
    password_repository.save(
        Password(
            id=password_id,
            name="Gmail",
            encrypted_value="encrypted(secret)",
            folder="default",
        )
    )
    password_vault_access_gateway.lock()

    with pytest.raises(PasswordEncryptionUnavailableError):
        use_case.execute(
            ListPasswordEventsCommand(
                password_id=password_id,
                requesting_user=ADMIN_USER,
            )
        )


# ── Actors ───────────────────────────────────────────────────────────

SERVICE_ACCOUNT_ID = UUID("5a5a5a5a-0000-0000-0000-000000000001")
DELETED_USER_ID = UUID("dededede-0000-0000-0000-000000000001")


def test_given_reads_by_a_human_and_a_machine_when_listing_events_then_each_actor_is_named_with_its_kind(
    use_case: ListPasswordEventsUseCase,
    password_repository: FakePasswordRepository,
    password_event_repository: FakePasswordEventRepository,
    user_info_gateway: FakeUserInfoGateway,
):
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")
    password_repository.save(Password(id=password_id, name="deploy-key", encrypted_value="x", folder="default"))
    user_info_gateway.set_principal(ADMIN_USER.user_id, "user", "Ada Admin")
    user_info_gateway.set_principal(SERVICE_ACCOUNT_ID, "service_account", "nightly-deploy")
    for hour, actor in enumerate((ADMIN_USER.user_id, SERVICE_ACCOUNT_ID, DELETED_USER_ID)):
        password_event_repository.append_event(
            event_id=UUID(int=hour + 1),
            event_type="PasswordAccessedEvent",
            occurred_on=datetime(2026, 2, 6, 10 + hour, 0, 0),
            password_id=password_id,
            actor_principal_id=actor,
            event_data={"password_id": str(password_id), "password_name": "deploy-key"},
        )

    response = use_case.execute(ListPasswordEventsCommand(password_id=password_id, requesting_user=ADMIN_USER))

    actors = {event.actor_principal_id: event.actor for event in response.events}
    assert actors == {
        str(ADMIN_USER.user_id): EventActor(kind="user", display_name="Ada Admin"),
        str(SERVICE_ACCOUNT_ID): EventActor(kind="service_account", display_name="nightly-deploy"),
        str(DELETED_USER_ID): None,
    }


# ── A recipient of a share ───────────────────────────────────────────

OWNER_GROUP_ID = UUID("0a000000-0000-0000-0000-000000000001")
RECIPIENT_GROUP_ID = UUID("0a000000-0000-0000-0000-000000000002")
OTHER_GROUP_ID = UUID("0a000000-0000-0000-0000-000000000003")
OWNER = AuthenticatedUser(user_id=UUID("0b000000-0000-0000-0000-000000000001"), roles=[])
OWNER_GROUP_MEMBER = AuthenticatedUser(user_id=UUID("0b000000-0000-0000-0000-000000000002"), roles=[])
RECIPIENT = AuthenticatedUser(user_id=UUID("0b000000-0000-0000-0000-000000000003"), roles=[])


@pytest.fixture
def shared_password_history(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository: FakePasswordEventRepository,
) -> UUID:
    password_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")
    password_repository.save(Password(id=password_id, name="Wiki", encrypted_value="x", folder="default"))
    password_permissions_repository.set_owner(OWNER_GROUP_ID, password_id)
    group_access_gateway.set_group_owner(OWNER_GROUP_ID, OWNER.user_id)
    group_access_gateway.add_group_member(OWNER_GROUP_ID, OWNER_GROUP_MEMBER.user_id)
    for group_id in (RECIPIENT_GROUP_ID, OTHER_GROUP_ID):
        password_permissions_repository.grant_access(group_id, password_id, PasswordPermission.READ)
    group_access_gateway.add_group_member(RECIPIENT_GROUP_ID, RECIPIENT.user_id)

    history = [
        ("shared with the recipient", "PasswordSharedEvent", OWNER, {"shared_with_group_id": str(RECIPIENT_GROUP_ID)}),
        ("shared elsewhere", "PasswordSharedEvent", OWNER, {"shared_with_group_id": str(OTHER_GROUP_ID)}),
        ("read by the owner", "PasswordAccessedEvent", OWNER, {}),
        ("read by the recipient", "PasswordAccessedEvent", RECIPIENT, {}),
        ("updated", "PasswordUpdatedEvent", OWNER, {}),
        (
            "expiry of the recipient's share",
            "PasswordShareExpirationUpdatedEvent",
            OWNER,
            {"shared_with_group_id": str(RECIPIENT_GROUP_ID)},
        ),
        ("unshared elsewhere", "PasswordUnsharedEvent", OWNER, {"unshared_with_group_id": str(OTHER_GROUP_ID)}),
    ]
    for hour, (label, event_type, actor, data) in enumerate(history):
        password_event_repository.append_event(
            event_id=UUID(int=hour + 1),
            event_type=event_type,
            occurred_on=datetime(2026, 2, 6, 10 + hour, 0, 0),
            password_id=password_id,
            actor_principal_id=actor.user_id,
            event_data={"label": label, **data},
        )
    return password_id


def _labels(use_case: ListPasswordEventsUseCase, password_id: UUID, user: AuthenticatedUser) -> set[str]:
    response = use_case.execute(ListPasswordEventsCommand(password_id=password_id, requesting_user=user))
    return {event.event_data["label"] for event in response.events}


def test_given_a_recipient_when_listing_events_then_only_its_shares_and_its_own_actions_are_shown(
    use_case: ListPasswordEventsUseCase, shared_password_history: UUID
):
    assert _labels(use_case, shared_password_history, RECIPIENT) == {
        "shared with the recipient",
        "read by the recipient",
        "expiry of the recipient's share",
    }


@pytest.mark.parametrize("user", [OWNER, OWNER_GROUP_MEMBER, ADMIN_USER], ids=["owner", "member", "admin"])
def test_given_the_owner_group_or_an_admin_when_listing_events_then_the_whole_history_is_shown(
    use_case: ListPasswordEventsUseCase, shared_password_history: UUID, user: AuthenticatedUser
):
    assert len(_labels(use_case, shared_password_history, user)) == 7


def test_given_a_link_issued_by_a_recipient_when_listing_events_then_its_anonymous_reads_are_not_shown_as_its_own(
    use_case: ListPasswordEventsUseCase,
    shared_password_history: UUID,
    password_event_repository: FakePasswordEventRepository,
):
    """A link read is filed under its issuer, but the reader is anonymous: an issuer who left the owner group
    must not keep following the reads of a link it no longer answers for."""
    password_event_repository.append_event(
        event_id=UUID(int=100),
        event_type="OneTimeLinkReadEvent",
        occurred_on=datetime(2026, 2, 7, 10, 0, 0),
        password_id=shared_password_history,
        actor_principal_id=RECIPIENT.user_id,
        event_data={"label": "link read", "actor": "anonymous"},
    )

    assert "link read" not in _labels(use_case, shared_password_history, RECIPIENT)


WITHDRAWN_GROUP_ID = UUID("0a000000-0000-0000-0000-000000000004")


def test_given_a_share_withdrawn_from_one_of_its_groups_when_listing_events_then_only_its_members_see_it(
    use_case: ListPasswordEventsUseCase,
    shared_password_history: UUID,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository: FakePasswordEventRepository,
):
    """The withdrawn group is no longer among the permissions: its members are found by a second lookup."""
    group_access_gateway.add_group_member(WITHDRAWN_GROUP_ID, RECIPIENT.user_id)
    other_recipient = AuthenticatedUser(user_id=UUID("0b000000-0000-0000-0000-000000000004"), roles=[])
    group_access_gateway.add_group_member(RECIPIENT_GROUP_ID, other_recipient.user_id)
    for hour, (label, event_type, key) in enumerate(
        [
            ("shared then", "PasswordSharedEvent", "shared_with_group_id"),
            ("withdrawn", "PasswordUnsharedEvent", "unshared_with_group_id"),
        ]
    ):
        password_event_repository.append_event(
            event_id=UUID(int=200 + hour),
            event_type=event_type,
            occurred_on=datetime(2026, 2, 8, 10 + hour, 0, 0),
            password_id=shared_password_history,
            actor_principal_id=OWNER.user_id,
            event_data={"label": label, key: str(WITHDRAWN_GROUP_ID)},
        )

    assert {"shared then", "withdrawn"} <= _labels(use_case, shared_password_history, RECIPIENT)
    assert not {"shared then", "withdrawn"} & _labels(use_case, shared_password_history, other_recipient)
