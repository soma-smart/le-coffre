from datetime import timedelta
from uuid import uuid4

import pytest

from identity_access_management_context.application.commands import AuthenticateTokenCommand
from identity_access_management_context.application.services.authentication import TokenAuthenticator
from identity_access_management_context.application.use_cases import AuthenticateTokenUseCase
from identity_access_management_context.domain.entities import ServiceAccount, TokenCredentialRecord, User
from identity_access_management_context.domain.events import (
    ServiceAccountCreatedEvent,
    ServiceAccountTokenRotatedEvent,
)
from identity_access_management_context.domain.exceptions import TokenAuthenticationError
from identity_access_management_context.domain.value_objects import TokenCredential
from shared_kernel.domain.exceptions import CredentialAuthenticationError

COARSENING = timedelta(minutes=5)
INACTIVITY = timedelta(days=180)


@pytest.fixture
def build_use_case(
    principal_repository,
    token_credential_record_repository,
    event_publisher,
    admin_event_repository,
    time_provider,
    service_account_repository,
    service_account_event_repository,
):
    def build(inactivity: timedelta = INACTIVITY):
        return AuthenticateTokenUseCase(
            TokenAuthenticator(
                principal_repository=principal_repository,
                token_credential_record_repository=token_credential_record_repository,
                time_provider=time_provider,
            ),
            token_credential_record_repository,
            service_account_repository,
            service_account_event_repository,
            event_publisher,
            admin_event_repository,
            time_provider,
            int(COARSENING.total_seconds()),
            int(inactivity.total_seconds()),
        )

    return build


@pytest.fixture
def use_case(build_use_case):
    return build_use_case()


@pytest.fixture
def user(user_repository):
    user = User(id=uuid4(), username="alice", email="alice@example.com", name="Alice", roles=["admin"])
    user_repository.save(user)
    return user


def test_given_a_user_token_when_authenticating_then_the_user_and_the_credential_are_resolved(
    use_case, user, token_credential_record_repository, time_provider
):
    token = token_credential_record_repository.issue(user.id, time_provider.get_current_time())
    (record,) = token_credential_record_repository.list_by_principal_id(user.id)

    response = use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert response.principal_id == user.id
    assert response.principal_kind == "user"
    assert response.roles == ["admin"]
    assert response.credential_id == record.id
    assert response.read_only is True


def test_given_a_service_account_token_when_authenticating_then_it_has_no_roles_and_may_only_read(
    use_case, service_account_repository, token_credential_record_repository, time_provider
):
    # Its record is not read-only, as for every service account: the kind decides.
    account = ServiceAccount.create(group_id=uuid4(), name="nightly-backup")
    service_account_repository.create([account])
    token = token_credential_record_repository.issue(account.id, time_provider.get_current_time(), read_only=False)

    response = use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert response.principal_kind == "service_account"
    assert response.roles == []
    assert response.read_only is True


def test_given_a_user_token_that_is_not_read_only_when_authenticating_then_it_keeps_its_roles(
    use_case, user, token_credential_record_repository, time_provider
):
    token = token_credential_record_repository.issue(user.id, time_provider.get_current_time(), read_only=False)

    response = use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert response.read_only is False
    assert response.roles == ["admin"]


def test_given_a_token_when_authenticating_then_its_use_is_recorded(
    use_case, user, token_credential_record_repository, time_provider
):
    issued_at = time_provider.get_current_time()
    token = token_credential_record_repository.issue(user.id, issued_at)
    time_provider.set_current_time(issued_at + COARSENING)

    use_case.execute(AuthenticateTokenCommand(token=token.value))

    (record,) = token_credential_record_repository.list_by_principal_id(user.id)
    assert record.last_used_at == issued_at + COARSENING


def _service_account_with_token(service_account_repository, token_credential_record_repository, issued_at):
    account = ServiceAccount.create(group_id=uuid4(), name="nightly-backup")
    service_account_repository.create([account])
    token = TokenCredential.generate()
    # As CreateServiceAccountUseCase issues it.
    token_credential_record_repository.create(
        [TokenCredentialRecord(principal_id=account.id, token_hash=token.hash, last_used_at=issued_at)]
    )
    return account, token


def test_given_a_service_account_never_used_when_its_token_authenticates_then_the_account_records_its_last_use(
    use_case, service_account_repository, token_credential_record_repository, time_provider
):
    # Moments after issuance: the token's own date is too recent to be rewritten.
    issued_at = time_provider.get_current_time()
    account, token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, issued_at
    )
    time_provider.set_current_time(issued_at + COARSENING / 2)

    use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert account.last_used_at == issued_at + COARSENING / 2


def test_given_a_service_account_token_unused_for_the_whole_limit_when_authenticating_then_it_is_refused(
    use_case, service_account_repository, token_credential_record_repository, admin_event_repository, time_provider
):
    issued_at = time_provider.get_current_time()
    account, token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, issued_at
    )
    time_provider.set_current_time(issued_at + INACTIVITY)

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert error.value.reason == "idle_token"
    (entry,) = admin_event_repository.events
    assert entry["event_data"]["principal_id"] == str(account.id)
    assert account.last_used_at is None, "a refused token is not a use"


def _undated_service_account_token(service_account_repository, token_credential_record_repository):
    """As a version that did not date the token issued it."""
    account = ServiceAccount.create(group_id=uuid4(), name="nightly-backup")
    service_account_repository.create([account])
    token = TokenCredential.generate()
    token_credential_record_repository.create([TokenCredentialRecord(principal_id=account.id, token_hash=token.hash)])
    return account, token


def _history(account, *events):
    return [
        event_class(
            event_id=uuid4(),
            occurred_on=occurred_on,
            actor_principal_id=uuid4(),
            service_account_id=account.id,
            service_account_name=account.name,
            group_id=account.group_id,
            group_name="Platform",
        )
        for event_class, occurred_on in events
    ]


def test_given_an_undated_token_when_the_limit_passes_since_its_rotation_then_it_is_refused(
    use_case,
    service_account_repository,
    token_credential_record_repository,
    service_account_event_repository,
    time_provider,
):
    created_at = time_provider.get_current_time()
    rotated_at = created_at + INACTIVITY / 2
    account, token = _undated_service_account_token(service_account_repository, token_credential_record_repository)
    service_account_event_repository.extend(
        _history(account, (ServiceAccountCreatedEvent, created_at), (ServiceAccountTokenRotatedEvent, rotated_at))
    )
    time_provider.set_current_time(rotated_at + INACTIVITY - timedelta(seconds=1))
    assert use_case.execute(AuthenticateTokenCommand(token=token.value)).principal_id == account.id
    token_credential_record_repository.credential_records[0].last_used_at = None
    time_provider.set_current_time(rotated_at + INACTIVITY)

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert error.value.reason == "idle_token"


def test_given_an_undated_token_never_rotated_when_the_limit_passes_since_creation_then_it_is_refused(
    use_case,
    service_account_repository,
    token_credential_record_repository,
    service_account_event_repository,
    time_provider,
):
    created_at = time_provider.get_current_time()
    account, token = _undated_service_account_token(service_account_repository, token_credential_record_repository)
    service_account_event_repository.extend(_history(account, (ServiceAccountCreatedEvent, created_at)))
    time_provider.set_current_time(created_at + INACTIVITY)

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert error.value.reason == "idle_token"


def test_given_an_undated_token_without_any_history_when_authenticating_then_it_is_refused(
    use_case, service_account_repository, token_credential_record_repository
):
    """Nothing shows the token is recent: renewing it gives a dated one."""
    _, token = _undated_service_account_token(service_account_repository, token_credential_record_repository)

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert error.value.reason == "idle_token"


def test_given_a_service_account_token_used_just_within_the_limit_when_authenticating_then_it_is_accepted(
    use_case, service_account_repository, token_credential_record_repository, time_provider
):
    issued_at = time_provider.get_current_time()
    account, token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, issued_at
    )
    time_provider.set_current_time(issued_at + INACTIVITY - timedelta(seconds=1))

    assert use_case.execute(AuthenticateTokenCommand(token=token.value)).principal_id == account.id


def test_given_a_used_service_account_token_when_the_limit_passes_since_its_issuance_then_it_still_works(
    use_case, service_account_repository, token_credential_record_repository, time_provider
):
    """The clock runs from the last use, not from issuance."""
    issued_at = time_provider.get_current_time()
    account, token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, issued_at
    )
    time_provider.set_current_time(issued_at + INACTIVITY / 2)
    use_case.execute(AuthenticateTokenCommand(token=token.value))
    time_provider.set_current_time(issued_at + INACTIVITY + timedelta(days=1))

    assert use_case.execute(AuthenticateTokenCommand(token=token.value)).principal_id == account.id


def test_given_the_limit_turned_off_when_an_old_service_account_token_authenticates_then_it_is_accepted(
    build_use_case, service_account_repository, token_credential_record_repository, time_provider
):
    issued_at = time_provider.get_current_time()
    account, token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, issued_at
    )
    time_provider.set_current_time(issued_at + INACTIVITY * 3)

    response = build_use_case(inactivity=timedelta(0)).execute(AuthenticateTokenCommand(token=token.value))

    assert response.principal_id == account.id


def test_given_a_user_token_with_no_idle_limit_of_its_own_when_long_unused_then_the_service_account_limit_ignores_it(
    use_case, user, token_credential_record_repository, time_provider
):
    issued_at = time_provider.get_current_time()
    token = token_credential_record_repository.issue(user.id, issued_at, expires_at=None, max_idle=None)
    time_provider.set_current_time(issued_at + INACTIVITY * 2)

    assert use_case.execute(AuthenticateTokenCommand(token=token.value)).principal_id == user.id


def test_given_a_service_account_used_moments_ago_when_its_token_authenticates_again_then_nothing_is_rewritten(
    use_case, service_account_repository, token_credential_record_repository, time_provider
):
    account, token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, time_provider.get_current_time()
    )
    first_use = time_provider.get_current_time()
    use_case.execute(AuthenticateTokenCommand(token=token.value))
    time_provider.set_current_time(first_use + COARSENING / 2)

    use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert account.last_used_at == first_use


def test_given_a_rotated_token_when_the_new_one_authenticates_moments_later_then_its_use_is_recorded(
    use_case, service_account_repository, token_credential_record_repository, time_provider
):
    # The owner checks that the token they just handed out works: the coarsening
    # window of the old token must not hide the new token's first use.
    first_use = time_provider.get_current_time()
    account, old_token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, first_use - COARSENING
    )
    use_case.execute(AuthenticateTokenCommand(token=old_token.value))
    new_token = TokenCredential.generate()
    token_credential_record_repository.replace_token_hashes(
        [old_token.hash], [new_token.hash], first_use + COARSENING / 4
    )
    time_provider.set_current_time(first_use + COARSENING / 2)

    use_case.execute(AuthenticateTokenCommand(token=new_token.value))

    assert account.last_used_at == first_use + COARSENING / 2


def test_given_a_rotation_during_a_request_of_the_old_token_when_its_use_is_recorded_then_nothing_is_marked_used(
    use_case, service_account_repository, token_credential_record_repository, time_provider, monkeypatch
):
    """The new token must not look used, to its owner, before anyone presented it."""
    issued_at = time_provider.get_current_time()
    account, old_token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, issued_at
    )
    rotated_at = issued_at + COARSENING / 2
    time_provider.set_current_time(rotated_at)
    touch_last_used = token_credential_record_repository.touch_last_used

    def rotate_then_touch(*args):
        # The rotation commits after the old token was checked, before its use is written.
        token_credential_record_repository.replace_token_hashes(
            [old_token.hash], [TokenCredential.generate().hash], rotated_at
        )
        return touch_last_used(*args)

    monkeypatch.setattr(token_credential_record_repository, "touch_last_used", rotate_then_touch)

    use_case.execute(AuthenticateTokenCommand(token=old_token.value))

    (record,) = token_credential_record_repository.list_by_principal_id(account.id)
    assert (record.last_used_at, account.last_used_at) == (rotated_at, None)


@pytest.mark.parametrize(
    ("repository", "write"),
    [("token_credential_record_repository", "touch_last_used"), ("service_account_repository", "record_use")],
)
def test_given_recording_the_use_fails_when_authenticating_then_the_caller_is_still_authenticated(
    use_case,
    service_account_repository,
    token_credential_record_repository,
    time_provider,
    request,
    monkeypatch,
    caplog,
    repository,
    write,
):
    account, token = _service_account_with_token(
        service_account_repository, token_credential_record_repository, time_provider.get_current_time()
    )

    def fail(*_args):
        # As a database error does, with the statement's parameters.
        raise RuntimeError(f"storage hiccup [parameters: ('{token.hash}',)]")

    monkeypatch.setattr(request.getfixturevalue(repository), write, fail)

    assert use_case.execute(AuthenticateTokenCommand(token=token.value)).principal_id == account.id
    assert "Could not record the use" in caplog.text
    assert token.hash not in caplog.text


def test_given_a_user_token_when_authenticating_then_no_service_account_use_is_recorded(
    use_case, user, service_account_repository, token_credential_record_repository, time_provider, monkeypatch
):
    token = token_credential_record_repository.issue(user.id, time_provider.get_current_time() - COARSENING)
    calls = []
    monkeypatch.setattr(service_account_repository, "record_use", lambda *args: calls.append(args))

    use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert calls == []


@pytest.mark.parametrize("value", ["short", "x" * 43])
def test_given_a_malformed_or_unknown_token_when_authenticating_then_it_is_refused(use_case, value):
    with pytest.raises(CredentialAuthenticationError):
        use_case.execute(AuthenticateTokenCommand(token=value))


@pytest.mark.parametrize(
    ("value", "reason"),
    [(None, "missing_token"), ("short", "malformed_token"), ("x" * 43, "unknown_token")],
)
def test_given_an_unusable_value_when_authenticating_then_the_reason_is_told(use_case, value, reason):
    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=value))

    assert error.value.reason == reason


def test_given_an_expired_token_when_authenticating_then_it_is_refused_as_unusable(
    use_case, user, token_credential_record_repository, time_provider
):
    now = time_provider.get_current_time()
    token = token_credential_record_repository.issue(user.id, now, expires_at=now)

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert error.value.reason == "unusable_token"


def test_given_a_user_token_when_a_service_account_is_required_then_it_is_refused(
    use_case, user, token_credential_record_repository, time_provider
):
    token = token_credential_record_repository.issue(user.id, time_provider.get_current_time())

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=token.value, required_kind="service_account"))

    assert error.value.reason == "principal_not_allowed"
    assert error.value.principal_id == user.id


def test_given_the_token_of_a_revoked_service_account_when_authenticating_then_it_is_refused(
    use_case, service_account_repository, token_credential_record_repository, time_provider
):
    """Revoking deletes the tokens: this guards a revocation that failed halfway."""
    now = time_provider.get_current_time()
    account = ServiceAccount.create(group_id=uuid4(), name="nightly-backup")
    service_account_repository.create([account])
    token = token_credential_record_repository.issue(account.id, now, read_only=False)
    service_account_repository.revoke([account.id], now)

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert error.value.reason == "inactive_principal"


def test_given_a_refused_token_when_authenticating_then_the_failure_is_recorded_without_the_token(
    use_case, user, token_credential_record_repository, admin_event_repository, time_provider
):
    token = token_credential_record_repository.issue(user.id, time_provider.get_current_time())

    with pytest.raises(TokenAuthenticationError):
        use_case.execute(
            AuthenticateTokenCommand(token=token.value, client_ip="203.0.113.7", required_kind="service_account")
        )

    (entry,) = admin_event_repository.events
    assert entry["event_type"] == "TokenAuthenticationFailedEvent"
    assert entry["actor_principal_id"] is None
    assert entry["event_data"] == {
        "reason": "principal_not_allowed",
        "client_ip": "203.0.113.7",
        "principal_id": str(user.id),
    }


@pytest.mark.parametrize(
    ("dependency", "write"),
    [("event_publisher", "publish"), ("admin_event_repository", "append_event")],
)
def test_given_recording_a_refusal_fails_when_authenticating_then_the_token_is_still_refused(
    use_case, request, monkeypatch, caplog, dependency, write
):
    def fail(*_args, **_kwargs):
        # As a database error does, with the statement's parameters.
        raise RuntimeError("storage hiccup [parameters: ('203.0.113.7',)]")

    monkeypatch.setattr(request.getfixturevalue(dependency), write, fail)

    with pytest.raises(TokenAuthenticationError) as error:
        use_case.execute(AuthenticateTokenCommand(token="x" * 43, client_ip="203.0.113.7"))

    assert error.value.reason == "unknown_token"
    assert "reason='unknown_token'" in caplog.text, "the reason must survive a failed audit write"
    assert "Could not record a token authentication failure: RuntimeError" in caplog.text
    assert "storage hiccup" not in caplog.text


def test_given_an_accepted_token_when_authenticating_then_nothing_is_recorded(
    use_case, user, token_credential_record_repository, admin_event_repository, time_provider
):
    token = token_credential_record_repository.issue(user.id, time_provider.get_current_time())

    use_case.execute(AuthenticateTokenCommand(token=token.value))

    assert admin_event_repository.events == []
