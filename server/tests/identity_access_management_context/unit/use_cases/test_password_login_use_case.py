from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import AdminLoginCommand
from identity_access_management_context.application.services.authentication.password_authenticator import (
    PasswordAuthenticator,
)
from identity_access_management_context.application.use_cases import (
    PasswordLoginUseCase,
)
from identity_access_management_context.domain.constants import ADMIN_ROLE
from identity_access_management_context.domain.entities import (
    PasswordCredentialRecord,
    User,
)
from identity_access_management_context.domain.events import (
    AdminLoginEvent,
    AdminLoginFailedEvent,
    LoginAttemptsSlowedEvent,
)
from identity_access_management_context.domain.exceptions import (
    AccountLockedException,
    AdminNotFoundException,
    InvalidCredentialsException,
)
from shared_kernel.domain.exceptions import CredentialAuthenticationError
from tests.fakes.fake_domain_event_publisher import FakeDomainEventPublisher
from tests.shared_kernel.fakes import FakeTimeGateway

from ..fakes import (
    FakeLoginLockoutGateway,
    FakePasswordCredentialRecordRepository,
    FakePasswordHashingGateway,
    FakeTokenGateway,
    FakeUserRepository,
)


@pytest.fixture
def use_case(
    password_authenticator,
    auth_session_repository,
    token_gateway: FakeTokenGateway,
    time_provider: FakeTimeGateway,
    event_publisher,
    admin_event_repository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    return PasswordLoginUseCase(
        password_authenticator,
        auth_session_repository,
        token_gateway,
        time_provider,
        event_publisher,
        admin_event_repository,
        login_lockout_gateway,
    )


def test_should_authenticate_admin_and_return_jwt_token(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(secure123!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)
    user = User(id=user_id, username="admin", email=email, name="Admin User", roles=[ADMIN_ROLE])
    user_repository.save(user)

    token_gateway.set_unique_jwt_part("uniqueness")

    command = AdminLoginCommand(email=email, password="secure123!")

    response = use_case.execute(command)

    assert response.jwt_token == f"jwt_token_for_{user_id}_uniqueness"
    assert response.admin_id == user_id
    assert response.email == email
    # Counted on entry like any attempt, then given back once the password proved right.
    assert login_lockout_gateway.attempts == [(email, "unknown")]
    assert login_lockout_gateway.successful_login_calls == [(email, "unknown")]


def test_should_raise_exception_for_wrong_password(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(secure123!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)

    command = AdminLoginCommand(email=email, password="wrong_password")

    with pytest.raises(InvalidCredentialsException):
        use_case.execute(command)

    assert login_lockout_gateway.attempts == [(email, "unknown")]
    assert login_lockout_gateway.successful_login_calls == []
    assert login_lockout_gateway.failed_login_calls == [(email, "unknown")]


def test_should_raise_exception_for_non_existent_admin(
    use_case: PasswordLoginUseCase,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    command = AdminLoginCommand(email="nonexistent@lecoffre.com", password="any_password")

    with pytest.raises(AdminNotFoundException):
        use_case.execute(command)

    assert login_lockout_gateway.attempts == [("nonexistent@lecoffre.com", "unknown")]
    assert login_lockout_gateway.successful_login_calls == []


def test_given_an_authentication_error_without_a_reason_when_logging_in_then_it_fails_like_a_login(
    use_case: PasswordLoginUseCase,
    admin_event_repository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    monkeypatch,
):
    """A subclass missing from the failure reasons is still audited and counted, not turned into a crash."""

    class ExpiredCredentialError(CredentialAuthenticationError): ...

    def expired(_self, _credential):
        raise ExpiredCredentialError()

    # Frozen dataclass: patched on the class, restored after the test
    monkeypatch.setattr(PasswordAuthenticator, "authenticate", expired)
    email = "expired@lecoffre.com"

    with pytest.raises(AdminNotFoundException):
        use_case.execute(AdminLoginCommand(email=email, password="any_password"))

    (stored,) = admin_event_repository.events
    assert stored["event_type"] == "AdminLoginFailedEvent"
    assert stored["event_data"]["reason"] == "Authentication failed"
    assert login_lockout_gateway.attempts == [(email, "unknown")]
    assert login_lockout_gateway.successful_login_calls == []


def test_should_return_refresh_token_on_successful_login(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(secure123!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)
    user = User(id=user_id, username="admin", email=email, name="Admin User", roles=[ADMIN_ROLE])
    user_repository.save(user)

    token_gateway.set_unique_jwt_part("uniqueness")

    command = AdminLoginCommand(email=email, password="secure123!")

    response = use_case.execute(command)

    assert response.refresh_token == f"refresh_token_for_{user_id}_uniqueness"
    assert response.refresh_token != response.jwt_token


def test_should_publish_admin_login_event_on_successful_login(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
    event_publisher: FakeDomainEventPublisher,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(secure123!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)
    user = User(id=user_id, username="admin", email=email, name="Admin User", roles=[ADMIN_ROLE])
    user_repository.save(user)
    token_gateway.set_unique_jwt_part("uniqueness")

    command = AdminLoginCommand(email=email, password="secure123!")
    use_case.execute(command)

    events = event_publisher.get_published_events_of_type(AdminLoginEvent)
    assert len(events) == 1
    assert events[0].admin_id == user_id
    assert events[0].email == email


def test_should_publish_admin_login_failed_event_on_wrong_password(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    event_publisher: FakeDomainEventPublisher,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(secure123!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)

    command = AdminLoginCommand(email=email, password="wrong_password")
    with pytest.raises(InvalidCredentialsException):
        use_case.execute(command)

    events = event_publisher.get_published_events_of_type(AdminLoginFailedEvent)
    assert len(events) == 1
    assert events[0].email == email
    assert events[0].reason == "Invalid credentials"


def test_should_publish_admin_login_failed_event_on_non_existent_admin(
    use_case: PasswordLoginUseCase,
    event_publisher: FakeDomainEventPublisher,
):
    command = AdminLoginCommand(email="nonexistent@lecoffre.com", password="any_password")
    with pytest.raises(AdminNotFoundException):
        use_case.execute(command)

    events = event_publisher.get_published_events_of_type(AdminLoginFailedEvent)
    assert len(events) == 1
    assert events[0].email == "nonexistent@lecoffre.com"
    assert events[0].reason == "User not found"


def test_should_store_admin_login_event_on_successful_login(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
    admin_event_repository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(secure123!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)
    user = User(id=user_id, username="admin", email=email, name="Admin User", roles=[ADMIN_ROLE])
    user_repository.save(user)
    token_gateway.set_unique_jwt_part("uniqueness")

    command = AdminLoginCommand(email=email, password="secure123!")
    use_case.execute(command)

    assert len(admin_event_repository.events) == 1
    stored = admin_event_repository.events[0]
    assert stored["event_type"] == "AdminLoginEvent"
    assert stored["actor_principal_id"] == user_id


def test_should_store_admin_login_failed_event_on_wrong_password(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    admin_event_repository,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(secure123!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)

    command = AdminLoginCommand(email=email, password="wrong_password")
    with pytest.raises(InvalidCredentialsException):
        use_case.execute(command)

    assert len(admin_event_repository.events) == 1
    stored = admin_event_repository.events[0]
    assert stored["event_type"] == "AdminLoginFailedEvent"
    assert stored["actor_principal_id"] is None


def test_should_store_admin_login_failed_event_on_non_existent_admin(
    use_case: PasswordLoginUseCase,
    admin_event_repository,
):
    command = AdminLoginCommand(email="nonexistent@lecoffre.com", password="any_password")
    with pytest.raises(AdminNotFoundException):
        use_case.execute(command)

    assert len(admin_event_repository.events) == 1
    stored = admin_event_repository.events[0]
    assert stored["event_type"] == "AdminLoginFailedEvent"
    assert stored["actor_principal_id"] is None


def test_given_admin_user_when_logging_in_should_receive_token_with_admin_role(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
):
    user_id = UUID("1a2b3c4d-0000-0000-0000-aabbccddeeff")
    email = "admin@lecoffre.com"
    password_hash = b"hashed(adminpass!)"

    credential_record = PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=password_hash)
    password_credential_record_repository.save(credential_record)
    user = User(id=user_id, username="admin", email=email, name="Admin User", roles=[ADMIN_ROLE])
    user_repository.save(user)

    token_gateway.set_unique_jwt_part("uniqueness")
    command = AdminLoginCommand(email=email, password="adminpass!")
    use_case.execute(command)

    assert token_gateway.last_generated_token is not None
    assert token_gateway.last_generated_token.roles == [ADMIN_ROLE]


def test_given_regular_user_when_logging_in_should_receive_token_with_empty_roles(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
):
    """
    Regression test: previously PasswordLoginUseCase (formerly AdminLoginUseCase) hardcoded roles=[ADMIN_ROLE] for
    every user. This meant a regular (non-admin) user would receive an admin JWT,
    allowing them to see all passwords. The fix looks up the user's actual roles.
    """
    user_id = UUID("deadbeef-1234-5678-abcd-000000000001")
    email = "user@lecoffre.com"
    password_hash = b"hashed(userpass!)"

    credential_record = PasswordCredentialRecord(
        principal_id=user_id,
        email=email,
        password_hash=password_hash,
    )
    password_credential_record_repository.save(credential_record)
    user = User(id=user_id, username="regularuser", email=email, name="Regular User", roles=[])
    user_repository.save(user)

    token_gateway.set_unique_jwt_part("uniqueness")
    command = AdminLoginCommand(email=email, password="userpass!")
    use_case.execute(command)

    assert token_gateway.last_generated_token is not None
    assert token_gateway.last_generated_token.roles == []
    assert ADMIN_ROLE not in token_gateway.last_generated_token.roles


# ── Login-lockout behavior ────────────────────────────────────────────


def test_given_locked_email_when_logging_in_should_raise_account_locked_exception(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_credential_record_repository.save(
        PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=b"hashed(secure123!)"),
    )
    login_lockout_gateway.force_lock(email, retry_after=42)

    command = AdminLoginCommand(email=email, password="secure123!")

    with pytest.raises(AccountLockedException) as excinfo:
        use_case.execute(command)

    assert excinfo.value.retry_after_seconds == 42


def test_given_locked_email_when_logging_in_should_not_call_password_verification(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    password_hashing_gateway: FakePasswordHashingGateway,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    """Regression: the lockout gate runs before ``_lookup_and_verify`` so
    ``bcrypt.verify`` is never invoked during an active lockout. If this test
    fails, the locked-401 path's latency differs from the invalid-credentials
    path's — an account-enumeration oracle."""
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_credential_record_repository.save(
        PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=b"hashed(secure123!)"),
    )
    login_lockout_gateway.force_lock(email, retry_after=10)
    assert password_hashing_gateway.get_verification_count() == 0

    with pytest.raises(AccountLockedException):
        use_case.execute(AdminLoginCommand(email=email, password="secure123!"))

    assert password_hashing_gateway.get_verification_count() == 0


def test_given_locked_email_when_logging_in_should_not_record_a_new_failed_login(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    """A locked attempt does not extend the lock — the gate short-circuits before
    the failure-recording branches in ``_lookup_and_verify`` can fire."""
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_credential_record_repository.save(
        PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=b"hashed(secure123!)"),
    )
    login_lockout_gateway.force_lock(email, retry_after=30)

    with pytest.raises(AccountLockedException):
        use_case.execute(AdminLoginCommand(email=email, password="secure123!"))

    assert login_lockout_gateway.attempts == []
    assert login_lockout_gateway.successful_login_calls == []


def test_given_a_client_address_when_logging_in_should_key_the_attempt_by_email_and_address(
    use_case: PasswordLoginUseCase,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    with pytest.raises(AdminNotFoundException):
        use_case.execute(AdminLoginCommand(email="nobody@lecoffre.com", password="x", client_ip="203.0.113.10"))

    assert login_lockout_gateway.attempts == [("nobody@lecoffre.com", "203.0.113.10")]


def test_given_a_slowed_down_email_when_logging_in_should_refuse_and_audit_it_as_too_many_attempts(
    use_case: PasswordLoginUseCase,
    password_hashing_gateway: FakePasswordHashingGateway,
    login_lockout_gateway: FakeLoginLockoutGateway,
    admin_event_repository,
):
    email = "admin@lecoffre.com"
    login_lockout_gateway.force_slowdown(email, retry_after=8)

    with pytest.raises(AccountLockedException) as excinfo:
        use_case.execute(AdminLoginCommand(email=email, password="secure123!"))

    assert excinfo.value.retry_after_seconds == 8
    assert password_hashing_gateway.get_verification_count() == 0
    (stored,) = admin_event_repository.events
    assert stored["event_data"]["reason"] == "Too many attempts"


def test_given_the_attempt_that_starts_a_slowdown_when_logging_in_should_announce_it_once(
    use_case: PasswordLoginUseCase,
    login_lockout_gateway: FakeLoginLockoutGateway,
    event_publisher: FakeDomainEventPublisher,
):
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    for _ in range(2):
        with pytest.raises(AdminNotFoundException):
            use_case.execute(AdminLoginCommand(email="target@lecoffre.com", password="guess"))

    (announced,) = event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent)
    assert announced.email == "target@lecoffre.com"


def test_given_the_attempt_that_starts_a_slowdown_when_it_is_spelled_differently_should_announce_the_counted_email(
    use_case: PasswordLoginUseCase,
    login_lockout_gateway: FakeLoginLockoutGateway,
    event_publisher: FakeDomainEventPublisher,
):
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    with pytest.raises(AdminNotFoundException):
        use_case.execute(AdminLoginCommand(email=" Target@LeCoffre.com ", password="guess"))

    (announced,) = event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent)
    assert announced.email == "target@lecoffre.com"


def test_given_the_attempt_that_starts_a_slowdown_when_the_password_is_right_should_not_announce_it(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    event_publisher: FakeDomainEventPublisher,
):
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_credential_record_repository.save(
        PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=b"hashed(secure123!)")
    )
    user_repository.save(User(id=user_id, username="admin", email=email, name="Admin User", roles=[ADMIN_ROLE]))
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    use_case.execute(AdminLoginCommand(email=email, password="secure123!"))

    assert event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent) == []
    assert login_lockout_gateway.successful_login_calls == [(email, "unknown")]


# ── Constant-time password verification (timing-attack mitigation) ──────
#
# When a user is not found, we still call bcrypt.verify() with a pre-computed
# dummy hash to ensure constant-time response latency (~260ms) regardless of
# whether the email exists or not. This prevents timing oracles that could
# enumerate valid emails by measuring response time differences.


def test_given_nonexistent_email_should_call_hashing_gateway_verify_with_dummy_hash(
    use_case: PasswordLoginUseCase,
    password_hashing_gateway: FakePasswordHashingGateway,
):
    """When a user lookup returns None, verify() must still be called
    (with the dummy hash) to ensure constant-time latency. This test
    verifies the mitigation for AUTH-VULN-09 (timing oracle on /api/auth/login)."""
    from identity_access_management_context.application.services.authentication.password_authenticator import (
        DUMMY_PASSWORD_HASH,
    )

    command = AdminLoginCommand(email="nonexistent@lecoffre.com", password="any_password")

    with pytest.raises(AdminNotFoundException):
        use_case.execute(command)

    # verify() must have been called exactly once with the dummy hash
    assert password_hashing_gateway.get_verification_count() == 1
    assert password_hashing_gateway.get_last_verified_password() == "any_password"
    assert password_hashing_gateway.get_last_verified_hash() == DUMMY_PASSWORD_HASH, (
        "verify() must be called with DUMMY_PASSWORD_HASH to ensure timing is constant regardless of email existence"
    )


def test_given_nonexistent_email_should_still_raise_admin_not_found(
    use_case: PasswordLoginUseCase,
):
    """Even though verify() is called with a dummy hash, the behavior is identical:
    we still raise AdminNotFoundException. The dummy hash is never a valid match,
    so the exception is guaranteed regardless of the verify() result."""
    command = AdminLoginCommand(email="nonexistent@lecoffre.com", password="any_password")

    with pytest.raises(AdminNotFoundException):
        use_case.execute(command)


def test_given_nonexistent_email_should_record_failed_login_after_dummy_verify(
    use_case: PasswordLoginUseCase,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    """Regression: even with the dummy verify() call, failed-login recording
    must still happen to support the lockout gateway's brute-force defense."""
    command = AdminLoginCommand(email="nonexistent@lecoffre.com", password="any_password")

    with pytest.raises(AdminNotFoundException):
        use_case.execute(command)

    assert login_lockout_gateway.attempts == [("nonexistent@lecoffre.com", "unknown")]
    assert login_lockout_gateway.successful_login_calls == []


# ── Lockout-gateway outage resilience ──────────────────────────────────
#
# Failures are counted on entry, before the password is checked, so there is no
# write left to lose on the failure path. A broken reset on success must still
# not deny a correct password: it would turn a counter-store outage into a full
# login outage.


def test_given_record_successful_login_raises_when_credentials_are_correct_should_still_issue_tokens(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    token_gateway: FakeTokenGateway,
    login_lockout_gateway: FakeLoginLockoutGateway,
    caplog: pytest.LogCaptureFixture,
):
    """A counter-reset outage on a valid login must not deny the user access.
    The worst case is that a stale failure count carries over — future logins
    for this user will hit the lockout sooner than expected, which is the
    conservative direction. Denying tokens here would turn a counter-store
    outage into a full login outage for users with correct credentials."""
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
    email = "admin@lecoffre.com"
    password_credential_record_repository.save(
        PasswordCredentialRecord(principal_id=user_id, email=email, password_hash=b"hashed(secure123!)"),
    )
    user_repository.save(User(id=user_id, username="admin", email=email, name="Admin User", roles=[ADMIN_ROLE]))
    token_gateway.set_unique_jwt_part("uniqueness")
    login_lockout_gateway.make_record_successful_raise(RuntimeError("lockout store unreachable"))

    with caplog.at_level(
        "ERROR", logger="identity_access_management_context.application.use_cases.password_login_use_case"
    ):
        response = use_case.execute(AdminLoginCommand(email=email, password="secure123!"))

    assert response.admin_id == user_id
    assert response.jwt_token
    errors = [rec for rec in caplog.records if rec.levelname == "ERROR" and "lockout" in rec.getMessage().lower()]
    assert errors, "counter-reset failure must log at ERROR"


def test_should_refuse_credentials_that_outlived_their_user(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    event_publisher,
):
    """Credentials with no user behind them must not authenticate.

    Deleting a user used to leave its PasswordCredentialRecord row in place. Falling back to
    an empty role set meant the deleted account still got a valid token, so the
    deletion did not actually revoke the ability to log in.
    """
    user_id = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e9")
    email = "deleted@lecoffre.com"

    password_credential_record_repository.save(
        PasswordCredentialRecord(
            principal_id=user_id,
            email=email,
            password_hash=b"hashed(secure123!)",
        )
    )
    # Deliberately no matching User row.

    command = AdminLoginCommand(email=email, password="secure123!")

    with pytest.raises(AdminNotFoundException):
        use_case.execute(command)

    assert login_lockout_gateway.attempts == [(email, "unknown")]
    assert login_lockout_gateway.successful_login_calls == []
    events = event_publisher.get_published_events_of_type(AdminLoginFailedEvent)
    assert [e.reason for e in events] == ["Orphaned credentials"]


def test_given_the_lookup_breaks_when_logging_in_should_report_the_attempt_unchecked_and_warn_no_one(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
    event_publisher: FakeDomainEventPublisher,
):
    def _outage(email: str):
        raise RuntimeError("database unreachable")

    password_credential_record_repository.get_by_email = _outage
    login_lockout_gateway.confirm_slowdown_on_next_failure()

    with pytest.raises(RuntimeError):
        use_case.execute(AdminLoginCommand(email="target@lecoffre.com", password="guess"))

    assert login_lockout_gateway.unchecked_attempt_calls == [("target@lecoffre.com", "unknown")]
    assert login_lockout_gateway.failed_login_calls == []
    assert event_publisher.get_published_events_of_type(LoginAttemptsSlowedEvent) == []


def test_given_the_failure_report_breaks_when_logging_in_should_still_refuse_the_password(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    def _outage(attempt_id: int):
        raise RuntimeError("lockout store unreachable")

    password_credential_record_repository.save(
        PasswordCredentialRecord(
            principal_id=UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5"),
            email="admin@lecoffre.com",
            password_hash=b"hashed(secure123!)",
        )
    )
    login_lockout_gateway.record_failed_login = _outage

    with pytest.raises(InvalidCredentialsException):
        use_case.execute(AdminLoginCommand(email="admin@lecoffre.com", password="wrong_password"))


def test_given_the_email_in_another_case_when_logging_in_then_the_account_is_found_and_counted_as_itself(
    use_case: PasswordLoginUseCase,
    password_credential_record_repository: FakePasswordCredentialRecordRepository,
    user_repository: FakeUserRepository,
    login_lockout_gateway: FakeLoginLockoutGateway,
):
    user_id = uuid4()
    password_credential_record_repository.save(
        PasswordCredentialRecord(principal_id=user_id, email="bob@example.com", password_hash=b"hashed(secure123!)")
    )
    user_repository.save(User(id=user_id, username="bob", email="bob@example.com", name="Bob", roles=[]))

    with pytest.raises(InvalidCredentialsException):
        use_case.execute(AdminLoginCommand(email=" BOB@example.com", password="wrong"))
    response = use_case.execute(AdminLoginCommand(email="Bob@Example.COM", password="secure123!"))

    assert response.admin_id == user_id
    assert login_lockout_gateway.failed_login_calls == [("bob@example.com", "unknown")]
    assert login_lockout_gateway.successful_login_calls == [("bob@example.com", "unknown")]
