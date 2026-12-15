from uuid import UUID

import pytest

from identity_access_management_context.application.commands import (
    UpdateUserPasswordCommand,
)
from identity_access_management_context.application.use_cases import (
    UpdateUserPasswordUseCase,
)
from identity_access_management_context.domain.entities import (
    PasswordCredentialRecord,
    User,
)
from identity_access_management_context.domain.events import LoginAttemptsSlowedEvent
from identity_access_management_context.domain.exceptions import (
    AccountLockedException,
    InvalidCredentialsException,
    UserNotFoundException,
)
from tests.identity_access_management_context.unit.fakes import (
    FakeLoginLockoutGateway,
    FakePasswordCredentialRecordRepository,
    FakePasswordHashingGateway,
    FakeTokenGateway,
    FakeUserRepository,
)
from tests.shared_kernel.fakes import FakeTimeGateway


@pytest.fixture
def use_case(
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    auth_session_repository,
    token_gateway: FakeTokenGateway,
    time_provider: FakeTimeGateway,
    token_credential_record_repository,
    domain_event_publisher,
    admin_event_repository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    return UpdateUserPasswordUseCase(
        password_credential_record_repository,
        password_hashing_gateway,
        user_repository,
        auth_session_repository,
        token_gateway,
        time_provider,
        token_credential_record_repository,
        domain_event_publisher,
        admin_event_repository,
        login_lockout_gateway,
    )


def test_given_valid_user_with_correct_old_password_when_updating_password_should_update_successfully(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    auth_session_repository,
    token_gateway: FakeTokenGateway,
    time_provider: FakeTimeGateway,
):
    # Arrange
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    old_password = "OldPassword123!"
    new_password = "NewPassword456!"

    # Create existing user with hashed old password
    user_password = PasswordCredentialRecord(
        principal_id=user_id,
        email="user@example.com",
        password_hash=password_hashing_gateway.hash(old_password),
    )
    password_credential_record_repository.save(user_password)
    user_repository.save(
        User(
            id=user_id,
            username="testuser",
            email="user@example.com",
            name="Test User",
            roles=["user"],
            current_refresh_token_jti="active-refresh-token-jti",
        )
    )
    existing_session = auth_session_repository.create_session(
        user_id,
        "refresh-token-jti-before-password-change",
        time_provider.get_current_time(),
    )

    command = UpdateUserPasswordCommand(
        user_id=user_id,
        old_password=old_password,
        new_password=new_password,
    )

    # Act
    token_gateway.set_unique_jwt_part("password-change")
    result = use_case.execute(command)

    # Assert
    (updated_user,) = password_credential_record_repository.list_by_principal_id(user_id)
    assert password_hashing_gateway.verify(new_password, updated_user.password_hash)
    assert not password_hashing_gateway.verify(old_password, updated_user.password_hash)
    authenticated_user = user_repository.get_by_id(user_id)
    assert authenticated_user is not None
    assert authenticated_user.session_invalid_before == time_provider.get_current_time().replace(microsecond=0)

    stale_session = auth_session_repository.sessions[existing_session.id]
    assert stale_session.invalidated_at == time_provider.get_current_time().replace(microsecond=0)
    current_session = auth_session_repository.get_active_by_principal_id_and_refresh_jti(
        user_id,
        "refresh-token-jti-password-change",
    )
    assert current_session is not None

    assert result.access_token == f"jwt_token_for_{user_id}_password-change"
    assert result.refresh_token == f"refresh_token_for_{user_id}_password-change"


def test_given_incorrect_old_password_when_updating_password_should_raise_invalid_credentials(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
):
    # Arrange
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    actual_password = "ActualPassword123!"
    wrong_old_password = "WrongPassword123!"
    new_password = "NewPassword456!"

    # Create existing user with hashed password
    user_password = PasswordCredentialRecord(
        principal_id=user_id,
        email="user@example.com",
        password_hash=password_hashing_gateway.hash(actual_password),
    )
    password_credential_record_repository.save(user_password)

    command = UpdateUserPasswordCommand(
        user_id=user_id,
        old_password=wrong_old_password,
        new_password=new_password,
    )

    # Act & Assert
    with pytest.raises(InvalidCredentialsException):
        use_case.execute(command)


def test_given_user_not_in_password_repository_when_updating_password_should_raise_user_not_found(
    use_case: UpdateUserPasswordUseCase,
):
    # Arrange
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")

    command = UpdateUserPasswordCommand(
        user_id=user_id,
        old_password="OldPassword123!",
        new_password="NewPassword456!",
    )

    # Act & Assert
    with pytest.raises(UserNotFoundException):
        use_case.execute(command)


def test_given_password_record_exists_but_user_missing_when_updating_password_then_does_not_persist_new_password(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    old_password = "OldPassword123!"
    new_password = "NewPassword456!"

    password_credential_record_repository.save(
        PasswordCredentialRecord(
            principal_id=user_id,
            email="user@example.com",
            password_hash=password_hashing_gateway.hash(old_password),
        )
    )

    command = UpdateUserPasswordCommand(
        user_id=user_id,
        old_password=old_password,
        new_password=new_password,
    )

    with pytest.raises(UserNotFoundException):
        use_case.execute(command)

    (unchanged_user_password,) = password_credential_record_repository.list_by_principal_id(user_id)
    assert password_hashing_gateway.verify(old_password, unchanged_user_password.password_hash)
    assert not password_hashing_gateway.verify(new_password, unchanged_user_password.password_hash)


def test_given_paired_extensions_when_password_changes_then_revokes_them_outright(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    token_credential_record_repository,
    time_provider: FakeTimeGateway,
):
    """Deleted outright: token credentials do not look at the session cutoff.

    A password change is the user saying "log everything out", so every token
    issued to their extensions goes with it.
    """
    user_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    now = time_provider.get_current_time()

    user_repository.save(User(id=user_id, username="u", email="u@example.com", name="U"))
    password_credential_record_repository.save(
        PasswordCredentialRecord(
            principal_id=user_id,
            email="u@example.com",
            password_hash=password_hashing_gateway.hash("old-password-long-enough"),
        )
    )
    token_credential_record_repository.issue(user_id, now)
    assert token_credential_record_repository.count_usable(user_id, now) == 1

    use_case.execute(
        UpdateUserPasswordCommand(
            user_id=user_id,
            old_password="old-password-long-enough",
            new_password="new-password-long-enough",
        )
    )

    assert token_credential_record_repository.list_by_principal_id(user_id) == []


def test_given_a_user_with_two_passwords_when_updating_then_only_the_one_matching_the_old_password_changes(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    for email, password in (("work@example.com", "WorkPassword123!"), ("home@example.com", "HomePassword123!")):
        password_credential_record_repository.save(
            PasswordCredentialRecord(
                principal_id=user_id, email=email, password_hash=password_hashing_gateway.hash(password)
            )
        )
    user_repository.save(User(id=user_id, username="testuser", email="work@example.com", name="Test User"))

    use_case.execute(
        UpdateUserPasswordCommand(user_id=user_id, old_password="HomePassword123!", new_password="NewPassword456!")
    )

    hashes = {c.email: c.password_hash for c in password_credential_record_repository.list_by_principal_id(user_id)}
    assert password_hashing_gateway.verify("WorkPassword123!", hashes["work@example.com"])
    assert password_hashing_gateway.verify("NewPassword456!", hashes["home@example.com"])


# ── Attempts at the current password ─────────────────────────────────

USER_ID = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
OLD_PASSWORD = "OldPassword123!"


def _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository) -> None:
    password_credential_record_repository.save(
        PasswordCredentialRecord(
            principal_id=USER_ID, email="user@example.com", password_hash=password_hashing_gateway.hash(OLD_PASSWORD)
        )
    )
    user_repository.save(User(id=USER_ID, username="testuser", email="user@example.com", name="Test User"))


def _change(use_case: UpdateUserPasswordUseCase, old_password: str) -> None:
    use_case.execute(
        UpdateUserPasswordCommand(
            user_id=USER_ID, old_password=old_password, new_password="NewPassword456!", client_ip="203.0.113.10"
        )
    )


def test_given_a_wrong_current_password_when_updating_then_the_attempt_counts_like_a_login(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)

    with pytest.raises(InvalidCredentialsException):
        _change(use_case, "WrongPassword123!")

    assert login_lockout_gateway.attempts == [("user@example.com", "203.0.113.10")]
    assert login_lockout_gateway.successful_login_calls == []
    assert login_lockout_gateway.failed_login_calls == [("user@example.com", "203.0.113.10")]


def test_given_too_many_attempts_when_updating_then_refuse_without_checking_the_password(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)
    login_lockout_gateway.force_lock("user@example.com", retry_after=42)
    checks_before = password_hashing_gateway.get_verification_count()

    with pytest.raises(AccountLockedException) as excinfo:
        _change(use_case, OLD_PASSWORD)

    assert excinfo.value.retry_after_seconds == 42
    assert password_hashing_gateway.get_verification_count() == checks_before
    (unchanged,) = password_credential_record_repository.list_by_principal_id(USER_ID)
    assert password_hashing_gateway.verify(OLD_PASSWORD, unchanged.password_hash)


def test_given_the_right_current_password_when_updating_then_the_count_is_cleared(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)

    _change(use_case, OLD_PASSWORD)

    assert login_lockout_gateway.successful_login_calls == [("user@example.com", "203.0.113.10")]


def test_given_the_attempt_that_starts_a_slowdown_when_updating_then_announce_it(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    domain_event_publisher,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    with pytest.raises(InvalidCredentialsException):
        _change(use_case, "WrongPassword123!")

    (announced,) = domain_event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent)
    assert announced.email == "user@example.com"


def test_given_several_passwords_reaching_a_slowdown_at_once_when_updating_then_warn_the_user_once(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    domain_event_publisher,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)
    password_credential_record_repository.save(
        PasswordCredentialRecord(
            principal_id=USER_ID, email="other@example.com", password_hash=password_hashing_gateway.hash(OLD_PASSWORD)
        )
    )
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    with pytest.raises(InvalidCredentialsException):
        _change(use_case, "WrongPassword123!")

    assert len(domain_event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent)) == 1


def test_given_the_check_breaks_when_updating_then_report_the_attempt_unchecked_and_warn_no_one(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    domain_event_publisher,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    def _outage(password: str, hashed_password: bytes) -> bool:
        raise RuntimeError("hashing unavailable")

    password_hashing_gateway.verify = _outage

    with pytest.raises(RuntimeError):
        _change(use_case, "WrongPassword123!")

    assert login_lockout_gateway.unchecked_attempt_calls == [("user@example.com", "203.0.113.10")]
    assert login_lockout_gateway.failed_login_calls == []
    assert domain_event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent) == []


def test_given_the_attempt_that_starts_a_slowdown_when_the_current_password_is_right_then_do_not_announce_it(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    domain_event_publisher,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    _change(use_case, OLD_PASSWORD)

    assert domain_event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent) == []


def test_given_the_counter_reset_fails_when_the_current_password_is_right_then_the_change_still_happens(
    use_case: UpdateUserPasswordUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    _user_with_password(password_credential_record_repository, password_hashing_gateway, user_repository)
    login_lockout_gateway.make_record_successful_raise(RuntimeError("lockout store unreachable"))

    _change(use_case, OLD_PASSWORD)

    (changed,) = password_credential_record_repository.list_by_principal_id(USER_ID)
    assert password_hashing_gateway.verify("NewPassword456!", changed.password_hash)
