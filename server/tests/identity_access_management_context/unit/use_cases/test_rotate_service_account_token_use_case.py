import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import (
    CreateServiceAccountCommand,
    RotateServiceAccountTokenCommand,
)
from identity_access_management_context.application.gateways import CannotRotateTokenCredentialError
from identity_access_management_context.application.use_cases import (
    CreateServiceAccountUseCase,
    RotateServiceAccountTokenUseCase,
)
from identity_access_management_context.domain.entities import Group, TokenCredentialRecord
from identity_access_management_context.domain.exceptions import (
    ServiceAccountAlreadyRevokedException,
    ServiceAccountHasSeveralTokensException,
    ServiceAccountNotFoundException,
    UserNotOwnerOfGroupException,
)
from identity_access_management_context.domain.value_objects import TokenCredential
from shared_kernel.domain.entities import AuthenticatedUser

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
LATER = datetime(2026, 2, 1, 12, 0, 0, tzinfo=UTC)
GROUP_ID = UUID("00000000-0000-0000-0000-0000000000b1")
GROUP_NAME = "Team"
OWNER_ID = UUID("00000000-0000-0000-0000-0000000000a1")
MEMBER_ID = UUID("00000000-0000-0000-0000-0000000000a2")
ADMIN_ID = UUID("00000000-0000-0000-0000-0000000000a3")


@pytest.fixture
def owner():
    return AuthenticatedUser(user_id=OWNER_ID, roles=[])


@pytest.fixture
def groups(group_repository, group_member_repository):
    group_repository.save_group(Group(id=GROUP_ID, name=GROUP_NAME, is_personal=False))
    group_member_repository.add_member(GROUP_ID, OWNER_ID, is_owner=True)
    group_member_repository.add_member(GROUP_ID, MEMBER_ID, is_owner=False)


@pytest.fixture
def create_use_case(
    service_account_repository,
    token_credential_record_repository,
    service_account_permission_service,
    event_publisher,
    service_account_event_repository,
    time_provider,
):
    time_provider.set_current_time(NOW)
    return CreateServiceAccountUseCase(
        service_account_repository,
        token_credential_record_repository,
        service_account_permission_service,
        event_publisher,
        service_account_event_repository,
        time_provider,
        max_active_accounts=3,
    )


@pytest.fixture
def use_case(
    service_account_repository,
    token_credential_record_repository,
    service_account_permission_service,
    event_publisher,
    service_account_event_repository,
    time_provider,
):
    return RotateServiceAccountTokenUseCase(
        service_account_repository,
        token_credential_record_repository,
        service_account_permission_service,
        event_publisher,
        service_account_event_repository,
        time_provider,
    )


@pytest.fixture
def account(create_use_case: CreateServiceAccountUseCase, owner, groups):
    return create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly-backup")
    )


def _rotate(use_case: RotateServiceAccountTokenUseCase, user, account_id):
    return use_case.execute(RotateServiceAccountTokenCommand(requesting_user=user, service_account_id=account_id))


def test_given_an_active_account_when_rotating_then_the_stored_hash_is_replaced(
    use_case,
    owner,
    account,
    token_credential_record_repository,
    service_account_event_repository,
    time_provider,
):
    time_provider.set_current_time(LATER)
    (old_record,) = token_credential_record_repository.list_by_principal_id(account.id)
    old_hash = old_record.token_hash

    rotated = _rotate(use_case, owner, account.id)

    (stored,) = token_credential_record_repository.list_by_principal_id(account.id)
    assert rotated.token != account.token
    assert stored.token_hash == hashlib.sha256(rotated.token.encode()).hexdigest()
    assert stored.token_hash != old_hash
    assert service_account_event_repository.events[-1]["occurred_on"] == LATER


def test_given_a_long_unused_token_when_rotating_then_the_new_token_idle_clock_starts_at_rotation(
    use_case, owner, account, token_credential_record_repository, time_provider
):
    time_provider.set_current_time(LATER)

    _rotate(use_case, owner, account.id)

    (stored,) = token_credential_record_repository.list_by_principal_id(account.id)
    assert stored.last_used_at == LATER


def test_given_a_rotation_when_it_succeeds_then_the_account_keeps_its_identity(
    use_case, owner, account, service_account_repository
):
    before = service_account_repository.accounts[account.id]
    name, group_id = before.name, before.group_id

    _rotate(use_case, owner, account.id)

    after = service_account_repository.accounts[account.id]
    assert (after.id, after.name, after.group_id) == (account.id, name, group_id)


def test_given_a_rotation_when_it_succeeds_then_the_creation_facts_are_untouched_and_the_rotation_is_dated(
    use_case,
    owner,
    account,
    service_account_event_repository,
    token_credential_record_repository,
    time_provider,
    monkeypatch,
):
    before = service_account_event_repository.get_lifecycle_facts([account.id])[0]
    replace_token_hashes = token_credential_record_repository.replace_token_hashes

    def replace_while_the_clock_moves(*args):
        # The old token works until the swap: the rotation is dated after it.
        replace_token_hashes(*args)
        time_provider.set_current_time(LATER)

    monkeypatch.setattr(token_credential_record_repository, "replace_token_hashes", replace_while_the_clock_moves)

    _rotate(use_case, owner, account.id)

    after = service_account_event_repository.get_lifecycle_facts([account.id])[0]
    assert (after.created_at, after.created_by_principal_id) == (before.created_at, before.created_by_principal_id)
    assert before.last_rotated_at is None
    assert after.last_rotated_at == LATER


def test_given_a_plain_member_when_rotating_then_it_is_refused(use_case, account, groups):
    with pytest.raises(UserNotOwnerOfGroupException):
        _rotate(use_case, AuthenticatedUser(user_id=MEMBER_ID, roles=[]), account.id)


def test_given_an_admin_who_is_not_an_owner_when_rotating_then_it_is_refused(use_case, account, groups):
    with pytest.raises(UserNotOwnerOfGroupException):
        _rotate(use_case, AuthenticatedUser(user_id=ADMIN_ID, roles=["admin"]), account.id)


def test_given_an_unknown_account_when_rotating_then_it_is_not_found(use_case, owner, groups):
    with pytest.raises(ServiceAccountNotFoundException):
        _rotate(use_case, owner, uuid4())


def test_given_a_revoked_account_when_rotating_then_it_is_refused_and_the_hash_stands(
    use_case, owner, account, service_account_repository, token_credential_record_repository
):
    service_account_repository.revoke([account.id], NOW)
    (credential_record,) = token_credential_record_repository.list_by_principal_id(account.id)

    with pytest.raises(ServiceAccountAlreadyRevokedException):
        _rotate(use_case, owner, account.id)

    assert token_credential_record_repository.list_by_principal_id(account.id) == [credential_record]


def test_given_a_revocation_landing_mid_rotation_when_rotating_then_it_is_refused_and_no_token_survives(
    use_case,
    owner,
    account,
    service_account_repository,
    token_credential_record_repository,
    service_account_event_repository,
    monkeypatch,
):
    """The revocation deletes the account's tokens after they were listed, before they are replaced."""
    replace = token_credential_record_repository.replace_token_hashes

    def revoke_then_replace(*args):
        token_credential_record_repository.delete_by_principal_ids([account.id])
        service_account_repository.revoke([account.id], NOW)
        replace(*args)

    monkeypatch.setattr(token_credential_record_repository, "replace_token_hashes", revoke_then_replace)
    events_before = len(service_account_event_repository.events)

    with pytest.raises(ServiceAccountAlreadyRevokedException):
        _rotate(use_case, owner, account.id)

    assert token_credential_record_repository.list_by_principal_id(account.id) == []
    assert len(service_account_event_repository.events) == events_before


def test_given_tokens_deleted_concurrently_when_rotating_then_it_is_refused(
    use_case, owner, account, token_credential_record_repository, monkeypatch
):
    def deleted_meanwhile(*_args):
        raise CannotRotateTokenCredentialError()

    monkeypatch.setattr(token_credential_record_repository, "replace_token_hashes", deleted_meanwhile)

    with pytest.raises(ServiceAccountAlreadyRevokedException):
        _rotate(use_case, owner, account.id)


def test_given_an_active_account_without_tokens_when_rotating_then_it_is_refused(
    use_case, owner, account, token_credential_record_repository
):
    """Tokens are deleted when an account is revoked: an account holding none has nothing to rotate."""
    token_credential_record_repository.delete_by_principal_ids([account.id])

    with pytest.raises(ServiceAccountAlreadyRevokedException):
        _rotate(use_case, owner, account.id)

    assert token_credential_record_repository.list_by_principal_id(account.id) == []


def test_given_a_rotation_when_it_succeeds_then_it_is_audited_without_the_token(
    use_case, owner, account, service_account_event_repository
):
    rotated = _rotate(use_case, owner, account.id)

    event = service_account_event_repository.events[-1]
    assert event["event_type"] == "ServiceAccountTokenRotatedEvent"
    assert event["actor_principal_id"] == OWNER_ID
    assert event["event_data"]["group_id"] == str(GROUP_ID)
    assert event["event_data"]["group_name"] == GROUP_NAME

    payload = json.dumps(event["event_data"])
    assert rotated.token not in payload
    assert hashlib.sha256(rotated.token.encode()).hexdigest() not in payload


def test_given_an_account_holding_several_tokens_when_rotating_then_it_is_refused_and_nothing_is_rotated(
    use_case, owner, account, token_credential_record_repository
):
    """The response carries one token: rotating several would hand back one and lock the others out."""
    token_credential_record_repository.create(
        [TokenCredentialRecord(principal_id=account.id, token_hash=TokenCredential.generate().hash)]
    )
    before = {record.token_hash for record in token_credential_record_repository.list_by_principal_id(account.id)}

    with pytest.raises(ServiceAccountHasSeveralTokensException):
        _rotate(use_case, owner, account.id)

    after = {record.token_hash for record in token_credential_record_repository.list_by_principal_id(account.id)}
    assert after == before
