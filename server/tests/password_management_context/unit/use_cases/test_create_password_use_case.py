from uuid import UUID

import pytest

from password_management_context.application.commands import CreatePasswordCommand
from password_management_context.application.use_cases import CreatePasswordUseCase
from password_management_context.domain.exceptions import (
    GroupNotFoundError,
    PasswordNotFoundError,
    UserNotOwnerOfGroupError,
)
from tests.shared_kernel.fakes import FakeEventPublisher

from ..fakes import (
    FakeGroupAccessGateway,
    FakePasswordEncryptionGateway,
    FakePasswordEventRepository,
    FakePasswordPermissionsRepository,
    FakePasswordRepository,
)

ANY_PASSWORD = "any_password"


@pytest.fixture
def use_case(
    password_repository: FakePasswordRepository,
    password_encryption_gateway: FakePasswordEncryptionGateway,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    domain_event_publisher: FakeEventPublisher,
    password_event_repository: FakePasswordEventRepository,
):
    return CreatePasswordUseCase(
        password_repository,
        password_encryption_gateway,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
    )


def test_given_user_owns_group_when_creating_password_with_all_optional_fields_should_return_password_id(
    use_case: CreatePasswordUseCase,
    password_repository: FakePasswordRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    name = "My Password"
    login = "My Login"
    url = "https://example.com"
    decrypted_password = ANY_PASSWORD

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=password_id,
        name=name,
        decrypted_password=decrypted_password,
        login=login,
        url=url,
    )

    result_id = use_case.execute(command)

    assert result_id == password_id
    saved_password = password_repository.get_by_id(password_id)
    assert saved_password is not None
    assert saved_password.name == name
    assert saved_password.login == login
    assert saved_password.url == url


def test_given_user_owns_group_when_creating_password_without_optional_fields_should_return_password_id(
    use_case: CreatePasswordUseCase,
    password_repository: FakePasswordRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    name = "My Password"
    decrypted_password = ANY_PASSWORD

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=password_id,
        name=name,
        decrypted_password=decrypted_password,
    )

    result_id = use_case.execute(command)

    assert result_id == password_id
    saved_password = password_repository.get_by_id(password_id)
    assert saved_password is not None
    assert saved_password.name == name
    assert saved_password.login is None
    assert saved_password.url is None


def test_given_user_not_owner_when_creating_password_should_raise_user_not_owner_error(
    use_case: CreatePasswordUseCase,
    group_access_gateway: FakeGroupAccessGateway,
):
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    other_user_id = UUID("3d742e0e-bb76-4728-83ef-8d546d7c62e8")

    group_access_gateway.set_group_owner(group_id, other_user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=password_id,
        name="My Password",
        decrypted_password=ANY_PASSWORD,
        login="My Login",
        url="https://example.com",
    )

    with pytest.raises(UserNotOwnerOfGroupError) as exc_info:
        use_case.execute(command)

    assert str(user_id) in str(exc_info.value)
    assert str(group_id) in str(exc_info.value)


def test_given_group_not_exists_when_creating_password_should_raise_group_not_found_error(
    use_case: CreatePasswordUseCase,
):
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=password_id,
        name="My Password",
        decrypted_password=ANY_PASSWORD,
        login="My Login",
        url="https://example.com",
    )

    with pytest.raises(GroupNotFoundError) as exc_info:
        use_case.execute(command)

    assert str(group_id) in str(exc_info.value)


def test_given_valid_password_when_creating_password_should_set_group_as_owner(
    use_case: CreatePasswordUseCase,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=password_id,
        name="My Password",
        decrypted_password=ANY_PASSWORD,
        login="My Login",
        url="https://example.com",
    )

    use_case.execute(command)

    assert password_permissions_repository.is_owner(group_id, password_id)


def test_given_password_with_uuid_when_creating_password_should_store_encrypted_value(
    use_case: CreatePasswordUseCase,
    password_repository: FakePasswordRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    uuid = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    name = "name"
    login = "My Login"
    url = "https://example.com"
    decrypted_password = ANY_PASSWORD
    expected_encrypted = "encrypted(" + decrypted_password + ")"

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=uuid,
        name=name,
        decrypted_password=decrypted_password,
        login=login,
        url=url,
    )

    password_id = use_case.execute(command)

    assert password_id == uuid

    saved_password = password_repository.get_by_id(password_id)
    assert saved_password.id == uuid
    assert saved_password.name == name
    assert saved_password.login == login
    assert saved_password.url == url
    assert saved_password.encrypted_value == expected_encrypted


def test_given_password_with_folder_when_creating_password_should_store_in_folder_encrypted(
    use_case: CreatePasswordUseCase,
    password_repository: FakePasswordRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    uuid = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    folder = "Work"
    name = "Slack"
    login = "My Login"
    url = "https://example.com"
    decrypted_password = ANY_PASSWORD
    expected_encrypted = "encrypted(" + decrypted_password + ")"

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=uuid,
        name=name,
        login=login,
        url=url,
        decrypted_password=decrypted_password,
        folder=folder,
    )

    password_id = use_case.execute(command)

    assert password_id == uuid
    saved_password = password_repository.get_by_id(password_id)
    assert saved_password.name == name
    assert saved_password.folder == folder
    assert saved_password.login == login
    assert saved_password.url == url
    assert saved_password.encrypted_value == expected_encrypted


def test_given_no_folder_specified_when_creating_password_should_use_default_folder(
    use_case: CreatePasswordUseCase,
    password_repository: FakePasswordRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    uuid = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    name = "Slack"
    login = "My Login"
    url = "https://example.com"
    decrypted_password = ANY_PASSWORD

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=uuid,
        name=name,
        login=login,
        url=url,
        decrypted_password=decrypted_password,
    )

    password_id = use_case.execute(command)

    assert password_id == uuid
    saved_password = password_repository.get_by_id(password_id)
    assert saved_password.folder == "default"
    assert saved_password.name == name
    assert saved_password.login == login
    assert saved_password.url == url


def test_given_valid_user_when_creating_password_should_set_permissions_for_user(
    use_case: CreatePasswordUseCase,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    uuid = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    name = "name"
    login = "My Login"
    url = "https://example.com"
    decrypted_password = ANY_PASSWORD

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=uuid,
        name=name,
        login=login,
        url=url,
        decrypted_password=decrypted_password,
    )

    use_case.execute(command)

    assert password_permissions_repository.is_owner(group_id, uuid)


def test_given_valid_password_when_creating_password_should_store_password_created_event(
    use_case: CreatePasswordUseCase,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository: FakePasswordEventRepository,
):
    uuid = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    name = "my-password"
    login = "My Login"
    url = "https://example.com"
    folder = "work"
    decrypted_password = ANY_PASSWORD

    group_access_gateway.set_group_owner(group_id, user_id)

    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=uuid,
        name=name,
        login=login,
        url=url,
        decrypted_password=decrypted_password,
        folder=folder,
    )

    use_case.execute(command)

    # Assert event was stored
    assert len(password_event_repository.events) == 1
    stored_event = password_event_repository.events[0]
    assert stored_event["event_type"] == "PasswordCreatedEvent"
    assert stored_event["password_id"] == uuid
    assert stored_event["actor_principal_id"] == user_id
    assert str(group_id) in str(stored_event["event_data"]["owner_group_id"])


@pytest.mark.parametrize(("folder", "expected"), [("   ", "default"), ("  Work ", "Work")])
def test_given_folder_with_surrounding_spaces_when_creating_password_should_store_it_trimmed(
    use_case: CreatePasswordUseCase,
    password_repository: FakePasswordRepository,
    group_access_gateway: FakeGroupAccessGateway,
    folder: str,
    expected: str,
):
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    group_access_gateway.set_group_owner(group_id, user_id)
    command = CreatePasswordCommand(
        principal_id=user_id,
        group_id=group_id,
        id=UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5"),
        name="Slack",
        decrypted_password=ANY_PASSWORD,
        folder=folder,
    )

    password_id = use_case.execute(command)

    assert password_repository.get_by_id(password_id).folder == expected


def test_given_the_group_deleted_while_the_password_is_saved_when_creating_then_nothing_is_left(
    use_case: CreatePasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository: FakePasswordEventRepository,
    monkeypatch,
):
    """The purge of the group may have run already: the password would outlive it."""
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    user_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e6")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e7")
    group_access_gateway.set_group_owner(group_id, user_id)
    set_owner = password_permissions_repository.set_owner

    def group_deleted_meanwhile(owner_id: UUID, owned_password_id: UUID) -> None:
        set_owner(owner_id, owned_password_id)
        group_access_gateway.delete_group(owner_id)

    monkeypatch.setattr(password_permissions_repository, "set_owner", group_deleted_meanwhile)

    with pytest.raises(GroupNotFoundError):
        use_case.execute(
            CreatePasswordCommand(
                principal_id=user_id, group_id=group_id, id=password_id, name="db", decrypted_password=ANY_PASSWORD
            )
        )

    with pytest.raises(PasswordNotFoundError):
        password_repository.get_by_id(password_id)
    assert password_permissions_repository.list_password_ids_owned_by(group_id) == []
    assert password_event_repository.events == []
