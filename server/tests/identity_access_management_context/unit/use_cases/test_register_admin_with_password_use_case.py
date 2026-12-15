from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import (
    RegisterAdminWithPasswordCommand,
)
from identity_access_management_context.application.use_cases import (
    RegisterAdminWithPasswordUseCase,
)
from identity_access_management_context.domain.entities import User
from identity_access_management_context.domain.events import AdminRegisteredEvent
from identity_access_management_context.domain.exceptions import (
    AdminAlreadyExistsException,
    CommonPasswordError,
    PasswordTooShortError,
)
from tests.fakes.fake_domain_event_publisher import FakeDomainEventPublisher

from ..fakes import (
    FakeGroupMemberRepository,
    FakeGroupRepository,
    FakePasswordCredentialRecordRepository,
    FakePasswordHashingGateway,
    FakeUserRepository,
)


@pytest.fixture
def use_case(
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    event_publisher,
    admin_event_repository,
):
    return RegisterAdminWithPasswordUseCase(
        password_credential_record_repository,
        password_hashing_gateway,
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        admin_event_repository,
    )


def test_should_register_first_admin_with_password_and_return_user_id(
    use_case: RegisterAdminWithPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password = "securepass12345!"
    display_name = "Admin User"

    command = RegisterAdminWithPasswordCommand(id=user_id, email=email, password=password, display_name=display_name)

    result = use_case.execute(command)

    assert result == user_id

    (saved_credential,) = password_credential_record_repository.list_by_principal_id(user_id)
    assert saved_credential.principal_id == user_id
    assert saved_credential.email == email
    assert saved_credential.password_hash == b"hashed(securepass12345!)"

    # Verify admin was created in user repository with admin role
    saved_user = user_repository.get_by_id(user_id)
    assert saved_user is not None
    assert "admin" in saved_user.roles


def test_should_raise_exception_when_admin_already_exists(
    use_case: RegisterAdminWithPasswordUseCase, user_repository: FakeUserRepository
):
    # First create an admin
    existing_admin_id = uuid4()
    existing_admin = User(
        id=existing_admin_id,
        username="existingadmin",
        email="existing@lecoffre.com",
        name="Existing Admin",
        roles=["admin"],
    )
    user_repository.save(existing_admin)

    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    command = RegisterAdminWithPasswordCommand(
        id=user_id,
        email="new@lecoffre.com",
        password="securepass12345!",
        display_name="New Admin",
    )

    with pytest.raises(AdminAlreadyExistsException):
        use_case.execute(command)


def test_should_hash_password_before_storing_credentials(
    use_case: RegisterAdminWithPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    plain_password = "my_plain_password"
    display_name = "Admin User"

    command = RegisterAdminWithPasswordCommand(
        id=user_id, email=email, password=plain_password, display_name=display_name
    )

    use_case.execute(command)

    (saved_credential,) = password_credential_record_repository.list_by_principal_id(user_id)
    assert saved_credential.password_hash == b"hashed(my_plain_password)"
    assert saved_credential.password_hash != plain_password


def test_should_delegate_admin_creation_to_user_management_context(
    use_case: RegisterAdminWithPasswordUseCase, user_repository: FakeUserRepository
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    display_name = "Admin User"

    command = RegisterAdminWithPasswordCommand(
        id=user_id, email=email, password="securepass12345!", display_name=display_name
    )

    use_case.execute(command)

    # Verify user was created in user repository
    created_user = user_repository.get_by_id(user_id)
    assert created_user is not None
    assert created_user.id == user_id
    assert created_user.email == email
    assert created_user.name == display_name
    assert "admin" in created_user.roles


def test_should_publish_admin_registered_event_on_successful_registration(
    use_case: RegisterAdminWithPasswordUseCase,
    event_publisher: FakeDomainEventPublisher,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"

    command = RegisterAdminWithPasswordCommand(
        id=user_id, email=email, password="securepass12345!", display_name="Admin User"
    )

    use_case.execute(command)

    events = event_publisher.get_published_events_of_type(AdminRegisteredEvent)
    assert len(events) == 1
    assert events[0].admin_id == user_id
    assert events[0].email == email


def test_should_store_admin_registered_event_on_successful_registration(
    use_case: RegisterAdminWithPasswordUseCase,
    admin_event_repository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"

    command = RegisterAdminWithPasswordCommand(
        id=user_id, email=email, password="securepass12345!", display_name="Admin User"
    )

    use_case.execute(command)

    assert len(admin_event_repository.events) == 1
    stored = admin_event_repository.events[0]
    assert stored["event_type"] == "AdminRegisteredEvent"
    assert stored["actor_principal_id"] == user_id


class TestPasswordPolicyEnforcement:
    """The IAM password policy is enforced through this use case, which builds a
    RawPassword before doing any work. These cases pin the policy at the use-case
    boundary (the reviewer's preferred altitude) rather than testing the value
    object directly.
    """

    def test_should_reject_a_password_shorter_than_the_minimum(
        self,
        use_case: RegisterAdminWithPasswordUseCase,
        password_credential_record_repository: FakePasswordCredentialRecordRepository,
    ):
        user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
        command = RegisterAdminWithPasswordCommand(
            id=user_id, email="admin@lecoffre.com", password="short", display_name="Admin User"
        )

        with pytest.raises(PasswordTooShortError):
            use_case.execute(command)

        # A rejected password must persist nothing: no orphaned admin credentials.
        assert password_credential_record_repository.list_by_principal_id(user_id) == []

    def test_should_reject_a_well_known_common_password(
        self,
        use_case: RegisterAdminWithPasswordUseCase,
        password_credential_record_repository: FakePasswordCredentialRecordRepository,
    ):
        user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
        command = RegisterAdminWithPasswordCommand(
            id=user_id, email="admin@lecoffre.com", password="passwordpassword", display_name="Admin User"
        )

        with pytest.raises(CommonPasswordError):
            use_case.execute(command)

        assert password_credential_record_repository.list_by_principal_id(user_id) == []

    def test_should_accept_a_password_merely_containing_a_common_word(
        self,
        use_case: RegisterAdminWithPasswordUseCase,
        password_credential_record_repository: FakePasswordCredentialRecordRepository,
    ):
        # Whole-string match, never substring: "SecurePassword123!" contains
        # "password" but is a fine password and must be accepted.
        user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
        command = RegisterAdminWithPasswordCommand(
            id=user_id, email="admin@lecoffre.com", password="SecurePassword123!", display_name="Admin User"
        )

        result = use_case.execute(command)

        assert result == user_id
        assert password_credential_record_repository.list_by_principal_id(user_id) != []


@pytest.mark.parametrize("failing_step", ["credential", "event"])
def test_given_a_step_failing_after_the_admin_is_created_when_registering_then_nothing_is_left_and_setup_can_be_retried(
    use_case: RegisterAdminWithPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    admin_event_repository,
    event_publisher: FakeDomainEventPublisher,
    monkeypatch,
    failing_step,
):
    """A half-created admin would make can_create_admin() refuse every retry, locking the instance out."""
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    command = RegisterAdminWithPasswordCommand(
        id=user_id, email="admin@lecoffre.com", password="securepass12345!", display_name="Admin User"
    )
    target, method = {
        "credential": (password_credential_record_repository, "save"),
        "event": (admin_event_repository, "append_event"),
    }[failing_step]
    original = getattr(target, method)

    def fail(*_args, **_kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(target, method, fail)

    with pytest.raises(RuntimeError):
        use_case.execute(command)

    assert user_repository.get_by_id(user_id) is None
    assert group_repository.get_by_principal_id(user_id) is None
    assert event_publisher.published_events == []

    monkeypatch.setattr(target, method, original)
    assert use_case.execute(command) == user_id


def test_given_an_email_in_mixed_case_when_registering_the_admin_then_it_is_stored_in_lower_case(
    use_case: RegisterAdminWithPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
):
    user_id = uuid4()

    use_case.execute(
        RegisterAdminWithPasswordCommand(
            id=user_id, email=" Admin@LeCoffre.com", password="securepass12345!", display_name="Admin"
        )
    )

    saved_user = user_repository.get_by_id(user_id)
    assert (saved_user.email, saved_user.username) == ("admin@lecoffre.com", "admin")
    (saved_credential,) = password_credential_record_repository.list_by_principal_id(user_id)
    assert saved_credential.email == "admin@lecoffre.com"
