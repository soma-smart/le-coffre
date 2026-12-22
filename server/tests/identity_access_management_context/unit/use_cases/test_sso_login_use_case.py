from datetime import datetime
from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import (
    SsoLoginCommand,
)
from identity_access_management_context.application.use_cases import (
    SsoLoginUseCase,
)
from identity_access_management_context.domain.entities import PasswordCredentialRecord, SsoConfiguration, User
from identity_access_management_context.domain.events import SsoLoginEvent
from identity_access_management_context.domain.exceptions import (
    EmailAlreadyUsedException,
    InvalidSsoCodeException,
    SsoConfigurationNotFoundError,
    SsoEmailNotVerifiedException,
)
from tests.fakes.fake_domain_event_publisher import FakeDomainEventPublisher
from tests.identity_access_management_context.unit.conftest import (
    create_sso_credential,
    create_sso_user_from_provider,
)
from tests.shared_kernel.fakes import FakeTimeGateway

from ..fakes import (
    FakeGroupMemberRepository,
    FakeGroupRepository,
    FakePasswordHashingGateway,
    FakeSsoConfigurationRepository,
    FakeSSOCredentialRecordRepository,
    FakeSsoEncryptionGateway,
    FakeSsoGateway,
    FakeTokenGateway,
    FakeUserRepository,
)


@pytest.fixture
def use_case(
    sso_gateway: FakeSsoGateway,
    sso_authenticator,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    password_credential_record_repository,
    auth_session_repository,
    password_hashing_gateway: FakePasswordHashingGateway,
    token_gateway: FakeTokenGateway,
    time_provider: FakeTimeGateway,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    sso_encryption_gateway: FakeSsoEncryptionGateway,
    event_publisher,
    sso_event_repository,
):
    return SsoLoginUseCase(
        sso_gateway=sso_gateway,
        sso_authenticator=sso_authenticator,
        sso_credential_record_repository=sso_credential_record_repository,
        user_repository=user_repository,
        password_credential_record_repository=password_credential_record_repository,
        auth_session_repository=auth_session_repository,
        password_hashing_gateway=password_hashing_gateway,
        token_gateway=token_gateway,
        time_provider=time_provider,
        group_repository=group_repository,
        group_member_repository=group_member_repository,
        sso_configuration_repository=sso_configuration_repository,
        sso_encryption_gateway=sso_encryption_gateway,
        event_publisher=event_publisher,
        sso_event_repository=sso_event_repository,
    )


@pytest.mark.asyncio
async def test_should_authenticate_existing_credential_and_return_jwt_token(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    token_gateway: FakeTokenGateway,
):
    # Arrange
    sso_code = "valid_sso_code_123"
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "user@example.com"
    display_name = "John Doe"
    sso_provider = "google"
    sso_user_id = "google_123456"

    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)
    existing_credential = create_sso_credential(user_id, sso_user_id, sso_provider)
    user_repository.save(
        User(
            id=user_id,
            username="johndoe",
            email=email,
            name=display_name,
            roles=[],
        )
    )

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )
    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    sso_credential_record_repository.create(existing_credential)
    token_gateway.set_unique_jwt_part("unique_token_part")

    command = SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce")

    # Act
    response = await use_case.execute(command)

    # Assert
    assert response.jwt_token == f"jwt_token_for_{user_id}_unique_token_part"
    assert response.user_id == user_id
    assert response.email == email
    assert response.display_name == display_name
    assert response.is_new_user is False


@pytest.mark.asyncio
async def test_should_raise_exception_for_invalid_sso_code(
    use_case: SsoLoginUseCase,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    # Arrange
    invalid_code = "invalid_sso_code_999"

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )
    command = SsoLoginCommand(code=invalid_code, code_verifier="verifier", nonce="nonce")

    # Act & Assert
    with pytest.raises(InvalidSsoCodeException) as exc_info:
        await use_case.execute(command)

    assert "Invalid SSO code" in str(exc_info.value)


@pytest.mark.asyncio
async def test_should_create_new_user_for_first_time_sso_login(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    # Arrange
    sso_code = "valid_new_user_code_456"
    email = "newuser@example.com"
    display_name = "Jane Smith"
    sso_provider = "azure"
    sso_user_id = "azure_789012"

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)

    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    assert sso_credential_record_repository.get_by_subject(sso_provider, sso_user_id) is None
    token_gateway.set_unique_jwt_part("new_user_token")

    command = SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce")

    # Act
    response = await use_case.execute(command)

    # Assert
    # Check that user was created in User repository
    created_user = user_repository.get_by_id(response.user_id)
    assert created_user is not None
    assert created_user.email == email
    assert created_user.name == display_name
    assert created_user.id == response.user_id


@pytest.mark.asyncio
async def test_should_update_last_login_for_existing_user_without_recreation(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    token_gateway: FakeTokenGateway,
):
    # Arrange
    sso_code = "existing_user_code_789"
    user_id = UUID("9a852f2e-cc76-4928-93ef-9d546d7c77e6")
    email = "existinguser@example.com"
    display_name = "Existing User"
    sso_provider = "okta"
    sso_user_id = "okta_345678"
    old_login_time = datetime(2024, 1, 1, 12, 0, 0)

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    existing_credential = create_sso_credential(user_id, sso_user_id, sso_provider, last_login=old_login_time)
    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)

    sso_credential_record_repository.create(existing_credential)
    user_repository.save(
        User(
            id=user_id,
            username="existinguser",
            email=email,
            name=display_name,
            roles=[],
        )
    )
    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    token_gateway.set_unique_jwt_part("existing_user_token")

    # Count initial users
    initial_users = user_repository.list_all()
    initial_user_count = len(initial_users)

    command = SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce")

    # Act
    await use_case.execute(command)

    # Assert
    # Check that NO new user was created
    current_users = user_repository.list_all()
    assert len(current_users) == initial_user_count

    # Check that last_login was updated
    updated_credential = sso_credential_record_repository.get_by_subject(sso_provider, sso_user_id)
    assert updated_credential.last_login > old_login_time


@pytest.mark.asyncio
async def test_should_return_refresh_token_on_successful_sso_login(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    token_gateway: FakeTokenGateway,
):
    sso_code = "valid_sso_code_123"
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "user@example.com"
    display_name = "John Doe"
    sso_provider = "google"
    sso_user_id = "google_123456"

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)
    existing_credential = create_sso_credential(user_id, sso_user_id, sso_provider)

    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    sso_credential_record_repository.create(existing_credential)
    user_repository.save(User(id=user_id, username="johndoe", email=email, name=display_name, roles=[]))
    token_gateway.set_unique_jwt_part("unique_token_part")

    command = SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce")

    response = await use_case.execute(command)

    assert response.refresh_token == f"refresh_token_for_{user_id}_unique_token_part"
    assert response.refresh_token != response.jwt_token


@pytest.mark.asyncio
async def test_when_no_sso_config_when_login_should_fail(use_case: SsoLoginUseCase):
    with pytest.raises(SsoConfigurationNotFoundError):
        await use_case.execute(SsoLoginCommand(code="invalid_code", code_verifier="verifier", nonce="nonce"))


@pytest.mark.asyncio
async def test_should_publish_sso_login_event_on_successful_login(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    token_gateway: FakeTokenGateway,
    event_publisher: FakeDomainEventPublisher,
):
    sso_code = "valid_sso_code_123"
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "user@example.com"
    display_name = "John Doe"
    sso_provider = "google"
    sso_user_id = "google_123456"

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)
    existing_credential = create_sso_credential(user_id, sso_user_id, sso_provider)

    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    sso_credential_record_repository.create(existing_credential)
    user_repository.save(User(id=user_id, username="johndoe", email=email, name=display_name, roles=[]))
    token_gateway.set_unique_jwt_part("unique_token_part")

    command = SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce")
    await use_case.execute(command)

    events = event_publisher.get_published_events_of_type(SsoLoginEvent)
    assert len(events) == 1
    assert events[0].user_id == user_id
    assert events[0].email == email
    assert events[0].is_new_user is False


@pytest.mark.asyncio
async def test_should_store_sso_login_event_on_successful_login(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    token_gateway: FakeTokenGateway,
    sso_event_repository,
):
    sso_code = "valid_sso_code_123"
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "user@example.com"
    display_name = "John Doe"
    sso_provider = "google"
    sso_user_id = "google_123456"

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)
    existing_credential = create_sso_credential(user_id, sso_user_id, sso_provider)

    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    sso_credential_record_repository.create(existing_credential)
    user_repository.save(User(id=user_id, username="johndoe", email=email, name=display_name, roles=[]))
    token_gateway.set_unique_jwt_part("unique_token_part")

    command = SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce")
    await use_case.execute(command)

    assert len(sso_event_repository.events) == 1
    stored = sso_event_repository.events[0]
    assert stored["event_type"] == "SsoLoginEvent"
    assert stored["actor_principal_id"] == user_id


@pytest.mark.asyncio
async def test_should_raise_runtime_error_when_existing_credential_has_no_corresponding_user(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    sso_code = "valid_code_orphan_sso"
    user_id = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    email = "orphan_sso@example.com"
    display_name = "Orphan SSO User"
    sso_provider = "google"
    sso_user_id = "google_orphan_123"

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)
    existing_credential = create_sso_credential(user_id, sso_user_id, sso_provider)

    sso_credential_record_repository.create(existing_credential)
    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    # Intentionally NOT seeding user_repository to trigger the RuntimeError

    with pytest.raises(RuntimeError, match="User should exist at this point"):
        await use_case.execute(SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce"))


@pytest.mark.asyncio
async def test_should_return_admin_role_in_token_when_sso_user_has_been_promoted(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    # Given an existing SSO user who has been promoted to admin in the DB
    sso_code = "valid_sso_code_promoted"
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "promoted_sso@example.com"
    display_name = "Promoted SSO User"
    sso_provider = "google"
    sso_user_id = "google_promoted_123"

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    sso_user_from_provider = create_sso_user_from_provider(email, display_name, sso_user_id, sso_provider)
    existing_credential = create_sso_credential(user_id, sso_user_id, sso_provider)

    sso_credential_record_repository.create(existing_credential)
    sso_gateway.set_valid_code(sso_code, sso_user_from_provider)
    token_gateway.set_unique_jwt_part("promoted_token_part")

    # User has been promoted to admin in the User repository
    promoted_user = User(
        id=user_id,
        username="promoted_sso",
        email=email,
        name=display_name,
        roles=["admin"],
    )
    user_repository.save(promoted_user)

    # When the SSO user logs in again (e.g. next day after token expiry)
    command = SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce")
    await use_case.execute(command)

    # Then the generated token should reflect the current DB roles
    generated_token = token_gateway.get_last_generated_token()
    assert generated_token is not None
    assert generated_token.roles == ["admin"]


@pytest.mark.asyncio
async def test_should_take_email_and_name_from_the_user_when_it_changed_since_linking(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    token_gateway: FakeTokenGateway,
):
    """The credential keeps no copy of the email or name, so a user updated since linking shows the update."""
    sso_code = "valid_sso_code_renamed"
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    sso_provider = "google"
    sso_user_id = "google_renamed"

    sso_configuration_repository.save(
        SsoConfiguration("client_id", "encrypted(client_secret)", "url", "auth", "token", "userinfo", None)
    )
    sso_gateway.set_valid_code(
        sso_code, create_sso_user_from_provider("old@example.com", "Old Name", sso_user_id, sso_provider)
    )
    sso_credential_record_repository.create(create_sso_credential(user_id, sso_user_id, sso_provider))
    user_repository.save(User(id=user_id, username="renamed", email="new@example.com", name="New Name", roles=[]))
    token_gateway.set_unique_jwt_part("renamed_token_part")

    response = await use_case.execute(SsoLoginCommand(code=sso_code, code_verifier="verifier", nonce="nonce"))

    assert response.email == "new@example.com"
    assert response.display_name == "New Name"
    assert token_gateway.get_last_generated_token().claims["display_name"] == "New Name"


@pytest.mark.asyncio
async def test_given_a_first_sso_login_with_the_email_of_an_existing_user_then_it_is_refused_and_nothing_is_linked(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    """Linking on email alone would hand the account to whoever controls that email at the provider."""
    existing = User(id=uuid4(), username="alice", email="alice@example.com", name="Alice")
    user_repository.save(existing)
    sso_configuration_repository.save(
        SsoConfiguration("client_id", "encrypted(client_secret)", "url", "auth", "token", "userinfo", None)
    )
    sso_gateway.set_valid_code(
        "code", create_sso_user_from_provider("alice@example.com", "Alice", "subject-1", "default")
    )

    with pytest.raises(EmailAlreadyUsedException):
        await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert sso_credential_record_repository.get_by_subject("default", "subject-1") is None
    assert [user.id for user in user_repository.list_all()] == [existing.id]


@pytest.mark.asyncio
async def test_given_a_first_sso_login_with_the_email_of_an_existing_user_in_another_case_then_it_is_refused(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    existing = User(id=uuid4(), username="alice", email="alice@example.com", name="Alice")
    user_repository.save(existing)
    sso_configuration_repository.save(
        SsoConfiguration("client_id", "encrypted(client_secret)", "url", "auth", "token", "userinfo", None)
    )
    sso_gateway.set_valid_code(
        "code", create_sso_user_from_provider("Alice@Example.com", "Alice", "subject-1", "default")
    )

    with pytest.raises(EmailAlreadyUsedException):
        await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert [user.id for user in user_repository.list_all()] == [existing.id]


@pytest.mark.asyncio
async def test_given_a_first_sso_login_with_an_email_in_mixed_case_then_the_user_is_stored_in_lower_case(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    user_repository: FakeUserRepository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    sso_configuration_repository.save(
        SsoConfiguration("client_id", "encrypted(client_secret)", "url", "auth", "token", "userinfo", None)
    )
    sso_gateway.set_valid_code(
        "code", create_sso_user_from_provider("Jane.Smith@Example.com", "Jane", "s-2", "default")
    )

    response = await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    (user,) = user_repository.list_all()
    assert (user.email, user.username) == ("jane.smith@example.com", "jane.smith")
    assert response.email == "jane.smith@example.com"


@pytest.mark.asyncio
async def test_given_a_first_sso_login_with_an_email_another_account_logs_in_with_then_it_is_refused(
    use_case: SsoLoginUseCase,
    sso_gateway: FakeSsoGateway,
    user_repository: FakeUserRepository,
    password_credential_record_repository,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    """The address would show the new user but sign the other account in."""
    alice = User(id=uuid4(), username="alice", email="alice@example.com", name="Alice")
    user_repository.save(alice)
    password_credential_record_repository.save(
        PasswordCredentialRecord(principal_id=alice.id, email="bob@example.com", password_hash=b"hash")
    )
    sso_configuration_repository.save(
        SsoConfiguration("client_id", "encrypted(client_secret)", "url", "auth", "token", "userinfo", None)
    )
    sso_gateway.set_valid_code("code", create_sso_user_from_provider("Bob@Example.com", "Bob", "s-3", "default"))

    with pytest.raises(EmailAlreadyUsedException):
        await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert [user.id for user in user_repository.list_all()] == [alice.id]


@pytest.fixture
def configured(sso_configuration_repository: FakeSsoConfigurationRepository):
    sso_configuration_repository.save(
        SsoConfiguration("client_id", "encrypted(client_secret)", "url", "auth", "token", "userinfo", None)
    )


@pytest.mark.asyncio
async def test_given_a_first_sso_login_with_an_email_the_provider_did_not_verify_then_nothing_is_created(
    use_case: SsoLoginUseCase,
    configured,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
):
    sso_gateway.set_valid_code(
        "code", create_sso_user_from_provider("eve@example.com", "Eve", "s-eve", "default", email_verified=False)
    )

    with pytest.raises(SsoEmailNotVerifiedException):
        await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert user_repository.list_all() == []
    assert group_repository.get_all() == []
    assert sso_credential_record_repository.get_by_subject("default", "s-eve") is None


@pytest.mark.asyncio
async def test_given_a_first_sso_login_with_a_verified_email_then_the_account_is_created_without_reading_discovery(
    use_case: SsoLoginUseCase, configured, sso_gateway: FakeSsoGateway, user_repository: FakeUserRepository
):
    sso_gateway.publishes_email_verified_claim = True
    sso_gateway.set_valid_code(
        "code", create_sso_user_from_provider("ann@example.com", "Ann", "s-ann", "default", email_verified=True)
    )

    await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert [user.email for user in user_repository.list_all()] == ["ann@example.com"]
    assert sso_gateway.discovery_reads == 0


@pytest.mark.asyncio
async def test_given_a_provider_that_publishes_the_claim_when_it_is_missing_at_a_first_login_then_it_is_refused(
    use_case: SsoLoginUseCase, configured, sso_gateway: FakeSsoGateway, user_repository: FakeUserRepository
):
    sso_gateway.publishes_email_verified_claim = True
    sso_gateway.set_valid_code("code", create_sso_user_from_provider("eve@example.com", "Eve", "s-eve", "default"))

    with pytest.raises(SsoEmailNotVerifiedException):
        await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert user_repository.list_all() == []


@pytest.mark.asyncio
async def test_given_a_provider_that_never_sends_the_claim_when_it_is_missing_at_a_first_login_then_it_is_accepted(
    use_case: SsoLoginUseCase, configured, sso_gateway: FakeSsoGateway, user_repository: FakeUserRepository
):
    """As Entra ID, which neither sends nor lists it."""
    sso_gateway.set_valid_code("code", create_sso_user_from_provider("ann@example.com", "Ann", "s-ann", "default"))

    await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert [user.email for user in user_repository.list_all()] == ["ann@example.com"]
    assert sso_gateway.discovery_reads == 1


@pytest.mark.asyncio
async def test_given_an_account_already_linked_when_the_provider_says_its_email_is_unverified_then_it_still_logs_in(
    use_case: SsoLoginUseCase,
    configured,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
):
    """Only the first login creates an account from the email: a linked one is found by its subject."""
    linked = User(id=uuid4(), username="ann", email="ann@example.com", name="Ann")
    user_repository.save(linked)
    sso_credential_record_repository.create(create_sso_credential(linked.id, "s-ann", "default"))
    sso_gateway.set_valid_code(
        "code", create_sso_user_from_provider("ann@example.com", "Ann", "s-ann", "default", email_verified=False)
    )

    response = await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert response.user_id == linked.id


@pytest.mark.asyncio
async def test_given_the_account_linked_while_discovery_is_read_when_logging_in_then_it_logs_in_to_that_account(
    use_case: SsoLoginUseCase,
    configured,
    sso_gateway: FakeSsoGateway,
    sso_credential_record_repository: FakeSSOCredentialRecordRepository,
    user_repository: FakeUserRepository,
):
    """Two first logins of the same person at once: the second finds the account the first created."""
    linked = User(id=uuid4(), username="ann", email="ann@example.com", name="Ann")

    def link_meanwhile():
        user_repository.save(linked)
        sso_credential_record_repository.create(create_sso_credential(linked.id, "s-ann", "default"))

    sso_gateway.while_reading_discovery = link_meanwhile
    sso_gateway.set_valid_code("code", create_sso_user_from_provider("ann@example.com", "Ann", "s-ann", "default"))

    response = await use_case.execute(SsoLoginCommand(code="code", code_verifier="verifier", nonce="nonce"))

    assert response.user_id == linked.id
    assert response.is_new_user is False


@pytest.mark.asyncio
async def test_the_login_hands_its_pkce_verifier_and_nonce_to_the_provider_check(
    use_case: SsoLoginUseCase, configured, sso_gateway: FakeSsoGateway
):
    sso_gateway.set_valid_code(
        "code", create_sso_user_from_provider("ann@example.com", "Ann", "s-ann", "default", email_verified=True)
    )

    await use_case.execute(SsoLoginCommand(code="code", code_verifier="browser-verifier", nonce="browser-nonce"))

    assert sso_gateway.last_callback_binding == ("browser-verifier", "browser-nonce")
