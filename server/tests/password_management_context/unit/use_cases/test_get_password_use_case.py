from datetime import datetime
from uuid import UUID, uuid4

import pytest

from password_management_context.application.commands import GetPasswordCommand
from password_management_context.application.use_cases import GetPasswordUseCase
from password_management_context.domain.entities import Password
from password_management_context.domain.exceptions import (
    PasswordAccessDeniedError,
    PasswordNotFoundError,
)
from password_management_context.domain.value_objects import (
    PasswordField,
    PasswordPermission,
)
from tests.fakes import FakeDomainEventPublisher
from tests.shared_kernel.fakes.fake_time_gateway import FakeTimeGateway

from ..fakes import (
    FakeGroupAccessGateway,
    FakePasswordEncryptionGateway,
    FakePasswordEventRepository,
    FakePasswordPermissionsRepository,
    FakePasswordRepository,
)


@pytest.fixture
def use_case(
    password_repository: FakePasswordRepository,
    password_encryption_gateway: FakePasswordEncryptionGateway,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    domain_event_publisher: FakeDomainEventPublisher,
    password_event_repository: FakePasswordEventRepository,
    time_gateway: FakeTimeGateway,
):
    return GetPasswordUseCase(
        password_repository,
        password_encryption_gateway,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        time_gateway,
    )


def test_given_user_with_read_permission_when_getting_password_should_return_decrypted_password(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    password_entity = Password(
        id=UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f"),
        name="Gmail",
        encrypted_value="encrypted(supersecret)",
        folder="default",
    )
    password_repository.save(password_entity)
    # Grant READ permission to group and set user as owner of group
    password_permissions_repository.grant_access(group_id, password_entity.id, PasswordPermission.READ)
    group_access_gateway.set_group_owner(group_id, user_id)

    # Add creation event
    password_event_repository.append_event(
        event_id=UUID("10e2eb69-5d6b-4500-947a-6636c8755b3f"),
        event_type="PasswordCreatedEvent",
        occurred_on=datetime(2025, 1, 1, 10, 0, 0),
        password_id=password_entity.id,
        actor_principal_id=user_id,
        event_data={
            "password_id": str(password_entity.id),
            "password_name": "Gmail",
            "owner_group_id": str(group_id),
            "folder": "default",
        },
    )

    command = GetPasswordCommand(requester_id=user_id, password_id=password_entity.id)
    result = use_case.execute(command)

    assert result.values == {PasswordField.PASSWORD: "supersecret"}


def test_given_user_without_access_when_getting_password_should_raise_access_denied_error(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
):
    user_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")
    password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")

    password = Password(
        id=password_id,
        name="name",
        encrypted_value="encrypted(secret123)",
        folder="folder",
    )
    password_repository.save(password)

    command = GetPasswordCommand(requester_id=user_id, password_id=password_id)
    with pytest.raises(PasswordAccessDeniedError):
        use_case.execute(command)


def test_given_password_not_exists_when_getting_password_should_raise_password_not_found_error(
    use_case: GetPasswordUseCase,
    password_permissions_repository: FakePasswordPermissionsRepository,
):
    user_id = UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f")
    non_existent_password_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")

    password_permissions_repository.set_owner(user_id, non_existent_password_id)

    command = GetPasswordCommand(requester_id=user_id, password_id=non_existent_password_id)
    with pytest.raises(PasswordNotFoundError):
        use_case.execute(command)


def test_given_user_is_owner_when_getting_password_should_return_decrypted_password(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    password_entity = Password(
        id=UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f"),
        name="Gmail",
        encrypted_value="encrypted(supersecret)",
        folder="default",
    )
    password_repository.save(password_entity)
    # Set group as owner and user as owner of group
    password_permissions_repository.set_owner(group_id, password_entity.id)
    group_access_gateway.set_group_owner(group_id, user_id)

    # Add creation event
    password_event_repository.append_event(
        event_id=UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e5"),
        event_type="PasswordCreatedEvent",
        occurred_on=datetime(2025, 1, 1, 10, 0, 0),
        password_id=password_entity.id,
        actor_principal_id=user_id,
        event_data={
            "password_id": str(password_entity.id),
            "password_name": "Gmail",
            "owner_group_id": str(group_id),
            "folder": "default",
        },
    )

    command = GetPasswordCommand(requester_id=user_id, password_id=password_entity.id)
    result = use_case.execute(command)

    assert result.values == {PasswordField.PASSWORD: "supersecret"}


def test_given_user_is_group_member_when_getting_password_should_return_decrypted_password(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    password_entity = Password(
        id=UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f"),
        name="Gmail",
        encrypted_value="encrypted(supersecret)",
        folder="default",
    )
    password_repository.save(password_entity)
    group_access_gateway.add_group_member(group_id, user_id)
    password_permissions_repository.grant_access(group_id, password_entity.id, PasswordPermission.READ)

    # Add creation event
    password_event_repository.append_event(
        event_id=UUID("0d742e0e-bb76-4728-83ef-8d546d7c62e5"),
        event_type="PasswordCreatedEvent",
        occurred_on=datetime(2025, 1, 1, 10, 0, 0),
        password_id=password_entity.id,
        actor_principal_id=user_id,
        event_data={
            "password_id": str(password_entity.id),
            "password_name": "Gmail",
            "owner_group_id": str(group_id),
            "folder": "default",
        },
    )

    command = GetPasswordCommand(requester_id=user_id, password_id=password_entity.id)
    result = use_case.execute(command)

    assert result.values == {PasswordField.PASSWORD: "supersecret"}


def test_given_a_token_when_getting_password_should_record_the_credential_it_came_through(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository,
):
    """After a stolen extension token, the trail must say which reads were its.

    The kind is recorded, never used to decide: an extension reads exactly
    what its user can read, so the only difference is in the audit log.
    """
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    password_entity = Password(
        id=UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f"),
        name="Gmail",
        encrypted_value="encrypted(supersecret)",
        folder="default",
    )
    password_repository.save(password_entity)
    password_permissions_repository.grant_access(group_id, password_entity.id, PasswordPermission.READ)
    group_access_gateway.set_group_owner(group_id, user_id)

    credential_id = uuid4()
    use_case.execute(
        GetPasswordCommand(requester_id=user_id, password_id=password_entity.id, credential_id=credential_id)
    )

    accessed = [e for e in password_event_repository.events if e["event_type"] == "PasswordAccessedEvent"]
    assert accessed[-1]["event_data"]["credential_id"] == str(credential_id)


def test_given_a_session_when_getting_password_should_record_no_credential(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    group_id = UUID("8d742e0e-bb76-4728-83ef-8d546d7c62e9")
    password_entity = Password(
        id=UUID("e0e2eb69-5d6b-4500-947a-6636c8755b3f"),
        name="Gmail",
        encrypted_value="encrypted(supersecret)",
        folder="default",
    )
    password_repository.save(password_entity)
    password_permissions_repository.grant_access(group_id, password_entity.id, PasswordPermission.READ)
    group_access_gateway.set_group_owner(group_id, user_id)

    use_case.execute(GetPasswordCommand(requester_id=user_id, password_id=password_entity.id))

    accessed = [e for e in password_event_repository.events if e["event_type"] == "PasswordAccessedEvent"]
    assert accessed[-1]["event_data"]["credential_id"] is None


# ── Choosing the fields ──────────────────────────────────────────────


class _NeverDecrypts(FakePasswordEncryptionGateway):
    def decrypt(self, ciphertext: str) -> str:
        raise AssertionError("decrypted a value nobody asked for")


@pytest.fixture
def use_case_that_cannot_decrypt(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    domain_event_publisher: FakeDomainEventPublisher,
    password_event_repository: FakePasswordEventRepository,
    time_gateway: FakeTimeGateway,
):
    return GetPasswordUseCase(
        password_repository,
        _NeverDecrypts(),
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        time_gateway,
    )


def _readable_password(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    reader_id: UUID,
) -> Password:
    group_id = uuid4()
    password_entity = Password(
        id=uuid4(),
        name="Deploy key",
        encrypted_value="encrypted(supersecret)",
        login="ci-bot",
        url=None,
    )
    password_repository.save(password_entity)
    password_permissions_repository.grant_access(group_id, password_entity.id, PasswordPermission.READ)
    group_access_gateway.add_group_member(group_id, reader_id)
    return password_entity


def test_given_every_field_asked_for_when_getting_password_should_return_each_and_none_for_an_empty_one(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    reader_id = uuid4()
    password_entity = _readable_password(
        password_repository, password_permissions_repository, group_access_gateway, reader_id
    )

    result = use_case.execute(
        GetPasswordCommand(requester_id=reader_id, password_id=password_entity.id, fields=frozenset(PasswordField))
    )

    assert result.values == {
        PasswordField.PASSWORD: "supersecret",
        PasswordField.LOGIN: "ci-bot",
        PasswordField.NAME: "Deploy key",
        PasswordField.URL: None,
    }


@pytest.mark.parametrize("field", list(PasswordField))
def test_given_one_field_asked_for_when_getting_password_should_return_that_field_alone(
    use_case: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    field: PasswordField,
):
    """Every field the allowlist offers is read: one added there and forgotten here would answer empty."""
    reader_id = uuid4()
    password_entity = _readable_password(
        password_repository, password_permissions_repository, group_access_gateway, reader_id
    )

    result = use_case.execute(
        GetPasswordCommand(requester_id=reader_id, password_id=password_entity.id, fields=frozenset({field}))
    )

    assert set(result.values) == {field}


def test_given_the_value_not_asked_for_when_getting_password_should_never_decrypt_it_but_record_the_access(
    use_case_that_cannot_decrypt: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    password_event_repository: FakePasswordEventRepository,
):
    reader_id = uuid4()
    password_entity = _readable_password(
        password_repository, password_permissions_repository, group_access_gateway, reader_id
    )

    result = use_case_that_cannot_decrypt.execute(
        GetPasswordCommand(
            requester_id=reader_id, password_id=password_entity.id, fields=frozenset({PasswordField.LOGIN})
        )
    )

    assert result.values == {PasswordField.LOGIN: "ci-bot"}
    accessed = [e for e in password_event_repository.events if e["event_type"] == "PasswordAccessedEvent"]
    assert len(accessed) == 1


def test_given_no_access_when_asking_only_for_the_login_should_raise_access_denied_error(
    use_case_that_cannot_decrypt: GetPasswordUseCase,
    password_repository: FakePasswordRepository,
):
    password_entity = Password(id=uuid4(), name="name", encrypted_value="encrypted(secret123)", login="ci-bot")
    password_repository.save(password_entity)

    with pytest.raises(PasswordAccessDeniedError):
        use_case_that_cannot_decrypt.execute(
            GetPasswordCommand(
                requester_id=uuid4(), password_id=password_entity.id, fields=frozenset({PasswordField.LOGIN})
            )
        )
