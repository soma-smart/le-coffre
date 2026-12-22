from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import DeleteUserCommand
from identity_access_management_context.application.use_cases import DeleteUserUseCase
from identity_access_management_context.domain.entities import (
    Group,
    PersonalGroup,
    ServiceAccount,
    TokenCredentialRecord,
    User,
)
from identity_access_management_context.domain.events import (
    ExtensionTokenRevokedEvent,
    GroupDeletedEvent,
    OwnerAddedToGroupEvent,
    ServiceAccountCreatedEvent,
    ServiceAccountIssuerLeftGroupEvent,
    UserDeletedEvent,
)
from identity_access_management_context.domain.exceptions import (
    CannotDeleteSoleOwnerOfUsedGroupsException,
    CannotHandOverToDeletedUserError,
    CannotHandOverToSelfError,
    GroupDecisionNotApplicableError,
    GroupHandOverFailedError,
    HandOverRecipientNotFoundError,
    UserNotFoundError,
)
from identity_access_management_context.domain.value_objects import DeleteOrphanedGroup, HandOverGroup, TokenCredential
from shared_kernel.adapters.primary.exceptions import NotAdminError
from shared_kernel.domain.entities import AuthenticatedUser
from tests.fakes import FakeDomainEventPublisher

from ..fakes import (
    FakeAuthSessionRepository,
    FakeGroupMemberRepository,
    FakeGroupRepository,
    FakeUserRepository,
)


@pytest.fixture
def use_case(
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    domain_event_publisher: FakeDomainEventPublisher,
    user_event_repository,
    one_time_link_revocation_gateway,
    token_credential_record_repository,
    admin_event_repository,
    time_provider,
    auth_session_repository,
    service_account_revocation_service,
    group_usage_gateway,
    service_account_departure_notice_service,
    group_passwords_purge_gateway,
    group_event_repository,
):
    return DeleteUserUseCase(
        user_repository,
        group_repository,
        group_member_repository,
        domain_event_publisher,
        user_event_repository,
        one_time_link_revocation_gateway,
        token_credential_record_repository,
        admin_event_repository,
        time_provider,
        auth_session_repository,
        service_account_revocation_service,
        group_usage_gateway,
        service_account_departure_notice_service,
        group_passwords_purge_gateway,
        group_event_repository,
    )


def test_given_admin_user_when_deleting_user_should_remove_user(
    use_case: DeleteUserUseCase, user_repository: FakeUserRepository
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    username = "testuser"
    email = "testuser@example.com"
    name = "User"

    user = User(id=user_uuid, username=username, email=email, name=name)
    user_repository.save(user)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])

    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert user_repository.get_by_id(user_uuid) is None


def test_given_non_admin_user_when_deleting_user_should_raise_not_admin_error(
    use_case: DeleteUserUseCase, user_repository: FakeUserRepository
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    regular_user_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")

    user = User(id=user_uuid, username="testuser", email="test@example.com", name="User")
    user_repository.save(user)

    regular_user = AuthenticatedUser(user_id=regular_user_uuid, roles=[])

    command = DeleteUserCommand(user_id=user_uuid, requesting_user=regular_user)

    with pytest.raises(NotAdminError):
        use_case.execute(command)


def test_given_admin_user_when_deleting_user_should_publish_user_deleted_event(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    domain_event_publisher: FakeDomainEventPublisher,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    username = "testuser"
    email = "testuser@example.com"
    name = "User"

    user = User(id=user_uuid, username=username, email=email, name=name)
    user_repository.save(user)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])

    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert len(domain_event_publisher.published_events) == 1
    published_event = domain_event_publisher.published_events[0]
    assert isinstance(published_event, UserDeletedEvent)
    assert published_event.user_id == user_uuid
    assert published_event.deleted_by_principal_id == admin_uuid


def test_given_user_in_multiple_groups_when_deleting_user_should_remove_from_all_groups(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    domain_event_publisher: FakeDomainEventPublisher,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    group1_id = UUID("223e4567-e89b-12d3-a456-426614174001")
    group2_id = UUID("323e4567-e89b-12d3-a456-426614174002")
    personal_group_id = UUID("423e4567-e89b-12d3-a456-426614174003")

    user = User(id=user_uuid, username="testuser", email="test@example.com", name="User")
    user_repository.save(user)

    group1 = Group(id=group1_id, name="Group 1", is_personal=False)
    group2 = Group(id=group2_id, name="Group 2", is_personal=False)
    personal_group = PersonalGroup(id=personal_group_id, name="Personal", principal_id=user_uuid)

    group_repository.save_group(group1)
    group_repository.save_group(group2)
    group_repository.save_personal_group(personal_group)

    group_member_repository.add_member(group1_id, user_uuid, is_owner=False)
    group_member_repository.add_member(group2_id, user_uuid, is_owner=False)
    group_member_repository.add_member(personal_group_id, user_uuid, is_owner=True)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])
    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert not group_member_repository.is_member(group1_id, user_uuid)
    assert not group_member_repository.is_member(group2_id, user_uuid)
    assert user_repository.get_by_id(user_uuid) is None


def test_given_user_with_personal_group_when_deleting_user_should_delete_personal_group(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    domain_event_publisher: FakeDomainEventPublisher,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    personal_group_id = UUID("423e4567-e89b-12d3-a456-426614174003")

    user = User(id=user_uuid, username="testuser", email="test@example.com", name="User")
    user_repository.save(user)

    personal_group = PersonalGroup(id=personal_group_id, name="Personal", principal_id=user_uuid)
    group_repository.save_personal_group(personal_group)
    group_member_repository.add_member(personal_group_id, user_uuid, is_owner=True)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])
    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert user_repository.get_by_id(user_uuid) is None
    assert group_repository.get_by_id(personal_group_id) is None


def test_given_user_owner_of_shared_group_when_deleting_user_should_delete_group_if_sole_owner(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    domain_event_publisher: FakeDomainEventPublisher,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")

    user = User(id=user_uuid, username="testuser", email="test@example.com", name="User")
    user_repository.save(user)

    group = Group(id=group_id, name="Shared Group", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, user_uuid, is_owner=True)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])
    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert user_repository.get_by_id(user_uuid) is None
    assert group_repository.get_by_id(group_id) is None


def test_given_user_owner_of_shared_group_when_deleting_user_should_keep_group_if_other_owners_exist(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    domain_event_publisher: FakeDomainEventPublisher,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    other_owner_uuid = UUID("523e4567-e89b-12d3-a456-426614174005")
    group_id = UUID("223e4567-e89b-12d3-a456-426614174001")

    user = User(id=user_uuid, username="testuser", email="test@example.com", name="User")
    user_repository.save(user)

    group = Group(id=group_id, name="Shared Group", is_personal=False)
    group_repository.save_group(group)
    group_member_repository.add_member(group_id, user_uuid, is_owner=True)
    group_member_repository.add_member(group_id, other_owner_uuid, is_owner=True)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])
    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert user_repository.get_by_id(user_uuid) is None
    assert group_repository.get_by_id(group_id) is not None
    assert not group_member_repository.is_member(group_id, user_uuid)


def test_given_user_when_deleting_should_publish_event_with_personal_group_id(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    group_repository: FakeGroupRepository,
    group_member_repository: FakeGroupMemberRepository,
    domain_event_publisher: FakeDomainEventPublisher,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    personal_group_id = UUID("423e4567-e89b-12d3-a456-426614174003")

    user = User(id=user_uuid, username="testuser", email="test@example.com", name="User")
    user_repository.save(user)

    personal_group = PersonalGroup(id=personal_group_id, name="Personal", principal_id=user_uuid)
    group_repository.save_personal_group(personal_group)
    group_member_repository.add_member(personal_group_id, user_uuid, is_owner=True)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])
    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert len(domain_event_publisher.published_events) == 1
    published_event = domain_event_publisher.published_events[0]
    assert isinstance(published_event, UserDeletedEvent)
    assert published_event.user_id == user_uuid
    assert published_event.deleted_by_principal_id == admin_uuid
    assert published_event.personal_group_id == personal_group_id


def test_given_admin_user_when_deleting_user_should_store_user_deleted_event(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    user_event_repository,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")

    user = User(id=user_uuid, username="testuser", email="test@example.com", name="User")
    user_repository.save(user)

    admin_user = AuthenticatedUser(user_id=admin_uuid, roles=["admin"])
    command = DeleteUserCommand(user_id=user_uuid, requesting_user=admin_user)

    use_case.execute(command)

    assert len(user_event_repository.events) == 1
    stored = user_event_repository.events[0]
    assert stored["event_type"] == "UserDeletedEvent"
    assert stored["actor_principal_id"] == admin_uuid


def test_given_deleted_user_should_invalidate_all_its_sessions(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    auth_session_repository: FakeAuthSessionRepository,
    time_provider,
):
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174030")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174031")
    user_repository.save(User(id=user_uuid, username="leaver", email="leaver@example.com", name="Leaver"))
    now = time_provider.get_current_time()
    sessions = [auth_session_repository.create_session(user_uuid, f"refresh-jti-{i}", now) for i in range(2)]
    admin_session = auth_session_repository.create_session(admin_uuid, "admin-refresh-jti", now)

    use_case.execute(DeleteUserCommand(user_id=user_uuid, requesting_user=AuthenticatedUser(admin_uuid, ["admin"])))

    assert all(session.invalidated_at == now for session in sessions)
    assert admin_session.invalidated_at is None


def test_given_user_with_extension_tokens_when_deleted_should_revoke_them_all(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    token_credential_record_repository,
    time_provider,
    domain_event_publisher: FakeDomainEventPublisher,
):
    """The revocation matrix line for account deletion.

    Extension tokens are the one credential that would otherwise survive: token
    validation resolves identity through the SSO table, whose row outlives the
    account, and skips the session_invalid_before cutoff once the user row is
    gone. Without this cascade a deleted SSO account keeps reading the vault
    until the token's absolute expiry, up to 30 days.
    """
    user_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_uuid = UUID("123e4567-e89b-12d3-a456-426614174001")
    now = time_provider.get_current_time()

    user_repository.save(User(id=user_uuid, username="u", email="u@example.com", name="U"))
    for _ in range(2):
        token_credential_record_repository.issue(user_uuid, now)
    assert token_credential_record_repository.count_usable(user_uuid, now) == 2

    use_case.execute(
        DeleteUserCommand(
            user_id=user_uuid,
            requesting_user=AuthenticatedUser(user_id=admin_uuid, roles=["admin"]),
        )
    )

    assert token_credential_record_repository.count_usable(user_uuid, now) == 0
    revocations = [
        event for event in domain_event_publisher.published_events if isinstance(event, ExtensionTokenRevokedEvent)
    ]
    assert len(revocations) == 1
    assert revocations[0].reason == "user_deleted"
    assert revocations[0].revoked_count == 2


def test_given_admin_deletion_when_revoking_extensions_then_credits_the_admin_not_the_victim(
    use_case: DeleteUserUseCase,
    user_repository: FakeUserRepository,
    token_credential_record_repository,
    admin_event_repository,
    time_provider,
):
    """Who did it, and whose tokens: two questions, two fields.

    The audit entry used to name the deleted user as the actor, while the
    UserDeletedEvent written a few lines later in the same use case named the
    administrator. One operation, two rows, two different actors, one of them
    wrong. And once the actor is corrected the owner has to travel in the
    payload, or the row says an administrator revoked something without saying
    whose.
    """
    user_id = UUID("123e4567-e89b-12d3-a456-426614174000")
    admin_id = UUID("123e4567-e89b-12d3-a456-426614174001")
    now = time_provider.get_current_time()

    user_repository.save(User(id=user_id, username="u", email="u@example.com", name="U"))
    token_credential_record_repository.issue(user_id, now)

    use_case.execute(
        DeleteUserCommand(
            user_id=user_id,
            requesting_user=AuthenticatedUser(user_id=admin_id, roles=["admin"]),
        )
    )

    entry = next(
        event for event in admin_event_repository.events if event["event_type"] == "ExtensionTokenRevokedEvent"
    )
    assert entry["actor_principal_id"] == admin_id
    assert entry["event_data"]["user_id"] == str(user_id)


def _user_with_personal_group(user_repository, group_repository, group_member_repository) -> tuple[UUID, UUID]:
    user_id, personal_group_id = uuid4(), uuid4()
    user_repository.save(User(id=user_id, username="bob", email="bob@example.com", name="Bob"))
    group_repository.save_personal_group(PersonalGroup(id=personal_group_id, name="Personal", principal_id=user_id))
    group_member_repository.add_member(personal_group_id, user_id, is_owner=True)
    return user_id, personal_group_id


def _service_account_with_token(
    service_account_repository, token_credential_record_repository, group_id, name="deploy"
):
    account = ServiceAccount.create(group_id=group_id, name=name)
    service_account_repository.create([account])
    token_credential_record_repository.create(
        [TokenCredentialRecord(principal_id=account.id, token_hash=TokenCredential.generate().hash)]
    )
    return account


def test_given_a_service_account_on_the_personal_group_when_deleting_the_user_then_it_is_revoked(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_repository,
    token_credential_record_repository,
):
    user_id, personal_group_id = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    account = _service_account_with_token(
        service_account_repository, token_credential_record_repository, personal_group_id
    )

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert not service_account_repository.accounts[account.id].is_active
    assert token_credential_record_repository.list_by_principal_id(account.id) == []


def test_given_a_service_account_on_a_solely_owned_group_when_deleting_the_user_then_it_is_revoked(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_repository,
    token_credential_record_repository,
):
    user_id, _ = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    group_id = uuid4()
    group_repository.save_group(Group(id=group_id, name="CI-Prod", is_personal=False))
    group_member_repository.add_member(group_id, user_id, is_owner=True)
    account = _service_account_with_token(service_account_repository, token_credential_record_repository, group_id)

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert group_repository.get_by_id(group_id) is None
    assert not service_account_repository.accounts[account.id].is_active
    assert token_credential_record_repository.list_by_principal_id(account.id) == []


def test_given_a_group_with_another_owner_when_deleting_the_user_then_its_service_accounts_stay_active(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_repository,
    token_credential_record_repository,
):
    user_id, _ = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    group_id = uuid4()
    group_repository.save_group(Group(id=group_id, name="CI-Prod", is_personal=False))
    group_member_repository.add_member(group_id, user_id, is_owner=True)
    group_member_repository.add_member(group_id, uuid4(), is_owner=True)
    account = _service_account_with_token(service_account_repository, token_credential_record_repository, group_id)

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert service_account_repository.accounts[account.id].is_active
    assert len(token_credential_record_repository.list_by_principal_id(account.id)) == 1


def test_given_service_accounts_when_deleting_the_user_then_each_revocation_credits_the_admin(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_repository,
    token_credential_record_repository,
    service_account_event_repository,
):
    user_id, personal_group_id = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    account = _service_account_with_token(
        service_account_repository, token_credential_record_repository, personal_group_id
    )
    admin_id = uuid4()

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(admin_id, ["admin"])))

    revocations = [
        e for e in service_account_event_repository.events if e["event_type"] == "ServiceAccountRevokedEvent"
    ]
    assert [
        (e["event_data"]["service_account_id"], e["event_data"]["group_name"], e["actor_principal_id"])
        for e in revocations
    ] == [(str(account.id), "Personal", admin_id)]


def test_given_a_service_account_id_when_deleting_it_as_a_user_then_nothing_is_touched(
    use_case: DeleteUserUseCase,
    service_account_repository,
    token_credential_record_repository,
    one_time_link_revocation_gateway,
    domain_event_publisher: FakeDomainEventPublisher,
    admin_event_repository,
):
    """Not a user: refused before any side effect, so the active account keeps its token."""
    account = _service_account_with_token(service_account_repository, token_credential_record_repository, uuid4())

    with pytest.raises(UserNotFoundError):
        use_case.execute(DeleteUserCommand(user_id=account.id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert service_account_repository.accounts[account.id].is_active
    assert len(token_credential_record_repository.list_by_principal_id(account.id)) == 1
    assert one_time_link_revocation_gateway.revoked_for == []
    assert domain_event_publisher.published_events == []
    assert admin_event_repository.events == []


def test_given_a_failure_while_revoking_when_deleting_the_user_then_nothing_is_deleted_yet(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_repository,
    token_credential_record_repository,
    monkeypatch,
):
    """Revoked before any group goes: a retry still finds the groups, and so the accounts."""
    user_id, personal_group_id = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    account = _service_account_with_token(
        service_account_repository, token_credential_record_repository, personal_group_id
    )

    def fail(ids, now):
        raise RuntimeError("connection lost")

    monkeypatch.setattr(service_account_repository, "revoke", fail)
    with pytest.raises(RuntimeError):
        use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert token_credential_record_repository.list_by_principal_id(account.id) == []
    assert group_repository.get_by_id(personal_group_id) is not None
    assert user_repository.get_by_id(user_id) is not None


def _issued_by(service_account_event_repository, account, issuer_id):
    service_account_event_repository.extend(
        [
            ServiceAccountCreatedEvent(
                event_id=uuid4(),
                occurred_on=datetime(2026, 1, 1, tzinfo=UTC),
                actor_principal_id=issuer_id,
                service_account_id=account.id,
                service_account_name=account.name,
                group_id=account.group_id,
                group_name="CI-Prod",
            )
        ]
    )


def test_given_a_surviving_group_where_the_user_issued_a_token_when_deleting_them_then_its_owners_are_told(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_repository,
    service_account_event_repository,
    token_credential_record_repository,
    event_publisher,
):
    user_id, _ = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    other_owner_id = uuid4()
    group_id = uuid4()
    group_repository.save_group(Group(id=group_id, name="CI-Prod", is_personal=False))
    group_member_repository.add_member(group_id, user_id, is_owner=True)
    group_member_repository.add_member(group_id, other_owner_id, is_owner=True)
    account = _service_account_with_token(service_account_repository, token_credential_record_repository, group_id)
    _issued_by(service_account_event_repository, account, user_id)
    departed_name = user_repository.get_by_id(user_id).name

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    (notice,) = event_publisher.get_published_events_of_type(ServiceAccountIssuerLeftGroupEvent)
    assert (notice.group_id, notice.group_name) == (group_id, "CI-Prod")
    assert (notice.departed_user_id, notice.departed_user_name) == (user_id, departed_name)
    assert notice.service_account_names == ("deploy",)
    assert notice.remaining_owner_ids == (other_owner_id,)


def test_given_the_notice_fails_when_deleting_a_user_then_the_deletion_still_completes(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_departure_notice_service,
    domain_event_publisher,
):
    user_id, personal_group_id = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    group_id = uuid4()
    group_repository.save_group(Group(id=group_id, name="CI-Prod", is_personal=False))
    group_member_repository.add_member(group_id, user_id, is_owner=True)
    group_member_repository.add_member(group_id, uuid4(), is_owner=True)

    def fail(*args, **kwargs):
        raise RuntimeError("service account store unavailable")

    service_account_departure_notice_service.notify_departure = fail

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert user_repository.get_by_id(user_id) is None
    assert group_repository.get_by_id(personal_group_id) is None
    assert len(domain_event_publisher.get_published_events_of_type(UserDeletedEvent)) == 1


def test_given_a_solely_owned_group_where_the_user_issued_a_token_when_deleting_them_then_nobody_is_told(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    service_account_repository,
    service_account_event_repository,
    token_credential_record_repository,
    event_publisher,
):
    """The group goes with its last owner and its accounts are revoked: there is nobody left to tell."""
    user_id, _ = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    group_id = uuid4()
    group_repository.save_group(Group(id=group_id, name="CI-Prod", is_personal=False))
    group_member_repository.add_member(group_id, user_id, is_owner=True)
    account = _service_account_with_token(service_account_repository, token_credential_record_repository, group_id)
    _issued_by(service_account_event_repository, account, user_id)

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert event_publisher.get_published_events_of_type(ServiceAccountIssuerLeftGroupEvent) == []


def _team(group_repository, group_member_repository, user_id, name, *, co_owner=False):
    group_id = uuid4()
    group_repository.save_group(Group(id=group_id, name=name, is_personal=False))
    group_member_repository.add_member(group_id, user_id, is_owner=True)
    if co_owner:
        group_member_repository.add_member(group_id, uuid4(), is_owner=True)
    return group_id


def test_given_the_sole_owner_of_groups_still_in_use_when_deleting_them_then_it_is_refused_before_any_change(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    group_usage_gateway,
    one_time_link_revocation_gateway,
    domain_event_publisher,
):
    user_id, personal_group_id = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    used = [_team(group_repository, group_member_repository, user_id, name) for name in ("Payroll", "Finance")]
    unused = _team(group_repository, group_member_repository, user_id, "Empty")
    for group_id in used:
        group_usage_gateway._set_usage_to_group(group_id)

    with pytest.raises(CannotDeleteSoleOwnerOfUsedGroupsException) as refused:
        use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert refused.value.group_names == ("Finance", "Payroll")
    assert str(refused.value) == (
        "Cannot delete this user: they are the only owner of 'Finance', 'Payroll'. "
        "Hand each of these groups over to another user or delete it with its passwords."
    )
    assert user_repository.get_by_id(user_id) is not None
    assert all(group_member_repository.is_owner(group_id, user_id) for group_id in [*used, unused])
    assert group_repository.get_by_id(personal_group_id) is not None
    assert one_time_link_revocation_gateway.revoked_for == []
    assert domain_event_publisher.published_events == []


def test_given_used_groups_that_keep_another_owner_when_deleting_the_user_then_it_goes_through(
    use_case: DeleteUserUseCase,
    user_repository,
    group_repository,
    group_member_repository,
    group_usage_gateway,
):
    """Only a group left without any owner is at stake; an unused one goes with its owner, as before."""
    user_id, _ = _user_with_personal_group(user_repository, group_repository, group_member_repository)
    co_owned = _team(group_repository, group_member_repository, user_id, "Payroll", co_owner=True)
    unused = _team(group_repository, group_member_repository, user_id, "Empty")
    group_usage_gateway._set_usage_to_group(co_owned)

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(uuid4(), ["admin"])))

    assert user_repository.get_by_id(user_id) is None
    assert group_repository.get_by_id(co_owned) is not None
    assert group_repository.get_by_id(unused) is None


@pytest.fixture
def user_with_personal_space(user_repository, group_repository, group_member_repository):
    user_id, personal_group_id = uuid4(), uuid4()
    user_repository.save(User(id=user_id, username="leaver", email="leaver@example.com", name="Leaver"))
    group_repository.save_personal_group(PersonalGroup(id=personal_group_id, name="Personal", principal_id=user_id))
    group_member_repository.add_member(personal_group_id, user_id, is_owner=True)
    return user_id, personal_group_id


def test_given_a_user_when_deleting_them_then_the_passwords_of_their_personal_space_are_purged(
    use_case, user_with_personal_space, group_passwords_purge_gateway
):
    user_id, personal_group_id = user_with_personal_space
    admin = AuthenticatedUser(user_id=uuid4(), roles=["admin"])

    use_case.execute(DeleteUserCommand(user_id=user_id, requesting_user=admin))

    assert set(group_passwords_purge_gateway.purged) == {(personal_group_id, admin.user_id)}


def test_given_a_user_when_deleting_them_then_a_last_purge_runs_once_their_personal_group_is_gone(
    use_case, user_with_personal_space, group_passwords_purge_gateway, group_repository, monkeypatch
):
    """A password added to it in the meantime would otherwise outlive the account."""
    user_id, personal_group_id = user_with_personal_space
    group_present_at_each_purge = []
    purge = group_passwords_purge_gateway.purge_group_passwords

    def recording_purge(group_id, deleted_by_principal_id):
        group_present_at_each_purge.append(group_repository.get_by_id(personal_group_id) is not None)
        return purge(group_id, deleted_by_principal_id)

    monkeypatch.setattr(group_passwords_purge_gateway, "purge_group_passwords", recording_purge)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(user_id=uuid4(), roles=["admin"]))
    )

    assert group_present_at_each_purge == [True, False]


def test_given_the_last_purge_fails_when_deleting_a_user_then_the_deletion_still_completes(
    use_case, user_with_personal_space, group_passwords_purge_gateway, user_repository, monkeypatch, caplog
):
    user_id, _ = user_with_personal_space
    calls = []

    def failing_second_purge(group_id, deleted_by_principal_id):
        calls.append(group_id)
        if len(calls) == 2:
            raise RuntimeError("storage hiccup")
        return 0

    monkeypatch.setattr(group_passwords_purge_gateway, "purge_group_passwords", failing_second_purge)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(user_id=uuid4(), roles=["admin"]))
    )

    assert user_repository.get_by_id(user_id) is None
    assert "Could not purge" in caplog.text


def test_given_the_purge_fails_when_deleting_a_user_then_the_account_stays_for_a_retry(
    use_case, user_with_personal_space, group_passwords_purge_gateway, user_repository, group_repository
):
    user_id, personal_group_id = user_with_personal_space
    group_passwords_purge_gateway.failure = RuntimeError("storage hiccup")

    with pytest.raises(RuntimeError):
        use_case.execute(
            DeleteUserCommand(user_id=user_id, requesting_user=AuthenticatedUser(user_id=uuid4(), roles=["admin"]))
        )

    assert user_repository.get_by_id(user_id) is not None
    assert group_repository.get_by_id(personal_group_id) is not None


# Decisions on the groups the user is the only owner of


@pytest.fixture
def leaver_with_used_team(user_with_personal_space, group_repository, group_member_repository, group_usage_gateway):
    user_id, _ = user_with_personal_space
    team_id = _team(group_repository, group_member_repository, user_id, "Payroll")
    group_usage_gateway._set_usage_to_group(team_id)
    return user_id, team_id


def _colleague(user_repository, name="Carol"):
    user_id = uuid4()
    user_repository.save(User(id=user_id, username=name.lower(), email=f"{name.lower()}@example.com", name=name))
    return user_id


ADMIN = AuthenticatedUser(user_id=uuid4(), roles=["admin"])


def test_given_a_hand_over_to_a_non_member_when_deleting_the_user_then_the_group_and_its_passwords_stay_with_them(
    use_case,
    leaver_with_used_team,
    user_repository,
    group_repository,
    group_member_repository,
    group_passwords_purge_gateway,
    domain_event_publisher,
    group_event_repository,
):
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
    )

    assert user_repository.get_by_id(user_id) is None
    assert group_repository.get_by_id(team_id) is not None
    assert group_member_repository.is_owner(team_id, carol)
    assert team_id not in {group_id for group_id, _ in group_passwords_purge_gateway.purged}
    [promoted] = domain_event_publisher.get_published_events_of_type(OwnerAddedToGroupEvent)
    assert (promoted.group_id, promoted.user_id, promoted.added_by_user_id) == (team_id, carol, ADMIN.user_id)
    assert [(entry["event_type"], entry["actor_principal_id"]) for entry in group_event_repository.events] == [
        ("UserAddedToGroupEvent", ADMIN.user_id),
        ("OwnerAddedToGroupEvent", ADMIN.user_id),
    ]


def test_given_a_hand_over_to_a_non_member_when_deleting_the_user_then_their_dead_links_are_revoked_first(
    use_case,
    leaver_with_used_team,
    user_repository,
    group_member_repository,
    one_time_link_revocation_gateway,
    monkeypatch,
):
    """Joining may give back access to a password; a link that died with that access must stay dead."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    member_when_revoked = []
    revoke = one_time_link_revocation_gateway.revoke_unreadable_for_user

    def spy(principal_id):
        if principal_id == carol:
            member_when_revoked.append(group_member_repository.is_member(team_id, carol))
        return revoke(principal_id)

    monkeypatch.setattr(one_time_link_revocation_gateway, "revoke_unreadable_for_user", spy)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
    )

    assert member_when_revoked == [False]


def test_given_the_history_fails_when_handing_over_to_a_non_member_then_the_new_owner_is_still_notified(
    use_case, leaver_with_used_team, user_repository, domain_event_publisher, group_event_repository, monkeypatch
):
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)

    def history_unavailable(**_):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(group_event_repository, "append_event", history_unavailable)

    with pytest.raises(RuntimeError):
        use_case.execute(
            DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
        )

    [promoted] = domain_event_publisher.get_published_events_of_type(OwnerAddedToGroupEvent)
    assert promoted.user_id == carol


def test_given_a_hand_over_to_a_member_when_deleting_the_user_then_they_are_promoted(
    use_case, leaver_with_used_team, user_repository, group_member_repository, group_event_repository
):
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    group_member_repository.add_member(team_id, carol, is_owner=False)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
    )

    assert group_member_repository.is_owner(team_id, carol)
    assert [entry["event_type"] for entry in group_event_repository.events] == ["OwnerAddedToGroupEvent"]


def test_given_a_hand_over_when_deleting_the_user_then_the_deletion_records_it(
    use_case, leaver_with_used_team, user_repository, user_event_repository
):
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
    )

    [entry] = user_event_repository.events
    assert entry["event_data"]["handed_over_groups"] == [{"group_id": str(team_id), "new_owner_id": str(carol)}]
    assert entry["event_data"]["deleted_groups"] == []


def test_given_a_deletion_decision_when_deleting_the_user_then_the_group_goes_with_its_passwords(
    use_case,
    leaver_with_used_team,
    user_repository,
    group_repository,
    group_passwords_purge_gateway,
    service_account_repository,
    token_credential_record_repository,
    domain_event_publisher,
    user_event_repository,
):
    user_id, team_id = leaver_with_used_team
    account = _service_account_with_token(service_account_repository, token_credential_record_repository, team_id)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
    )

    assert user_repository.get_by_id(user_id) is None
    assert group_repository.get_by_id(team_id) is None
    assert (team_id, ADMIN.user_id) in group_passwords_purge_gateway.purged
    assert not service_account_repository.accounts[account.id].is_active
    [deleted] = domain_event_publisher.get_published_events_of_type(GroupDeletedEvent)
    assert (deleted.group_id, deleted.deleted_by_principal_id) == (team_id, ADMIN.user_id)
    assert user_event_repository.events[0]["event_data"]["deleted_groups"] == [str(team_id)]


def test_given_the_purge_of_a_deleted_group_fails_when_deleting_the_user_then_the_account_stays_for_a_retry(
    use_case, leaver_with_used_team, user_repository, group_repository, group_passwords_purge_gateway
):
    user_id, team_id = leaver_with_used_team
    group_passwords_purge_gateway.failure = RuntimeError("storage hiccup")

    with pytest.raises(RuntimeError):
        use_case.execute(
            DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
        )

    assert user_repository.get_by_id(user_id) is not None
    assert group_repository.get_by_id(team_id) is not None


def _refused_without_change(use_case, command, user_repository, group_member_repository, team_id, events, error):
    with pytest.raises(error):
        use_case.execute(command)
    assert user_repository.get_by_id(command.user_id) is not None
    assert group_member_repository.is_owner(team_id, command.user_id)
    assert [member.principal_id for member in group_member_repository.get_members(team_id)] == [command.user_id]
    assert events.published_events == []


def test_given_a_hand_over_to_the_requesting_admin_when_deleting_the_user_then_it_is_refused_before_any_change(
    use_case, leaver_with_used_team, user_repository, group_member_repository, domain_event_publisher
):
    user_id, team_id = leaver_with_used_team
    user_repository.save(User(id=ADMIN.user_id, username="admin", email="admin@example.com", name="Admin"))
    command = DeleteUserCommand(
        user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(ADMIN.user_id)}
    )

    _refused_without_change(
        use_case,
        command,
        user_repository,
        group_member_repository,
        team_id,
        domain_event_publisher,
        CannotHandOverToSelfError,
    )


def test_given_a_hand_over_to_the_deleted_user_when_deleting_them_then_it_is_refused_before_any_change(
    use_case, leaver_with_used_team, user_repository, group_member_repository, domain_event_publisher
):
    user_id, team_id = leaver_with_used_team
    command = DeleteUserCommand(
        user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(user_id)}
    )

    _refused_without_change(
        use_case,
        command,
        user_repository,
        group_member_repository,
        team_id,
        domain_event_publisher,
        CannotHandOverToDeletedUserError,
    )


def test_given_a_hand_over_to_an_unknown_user_when_deleting_the_user_then_it_is_refused_before_any_change(
    use_case, leaver_with_used_team, user_repository, group_member_repository, domain_event_publisher
):
    user_id, team_id = leaver_with_used_team
    command = DeleteUserCommand(
        user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(uuid4())}
    )

    _refused_without_change(
        use_case,
        command,
        user_repository,
        group_member_repository,
        team_id,
        domain_event_publisher,
        HandOverRecipientNotFoundError,
    )


@pytest.mark.parametrize("kind", ["co_owned", "unused", "unknown"])
def test_given_a_decision_on_a_group_that_needs_none_when_deleting_the_user_then_it_is_refused_before_any_change(
    kind,
    use_case,
    leaver_with_used_team,
    user_repository,
    group_repository,
    group_member_repository,
    group_usage_gateway,
    domain_event_publisher,
):
    """Handing over is only offered for the groups the deletion would leave without owner."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    if kind == "co_owned":
        other = _team(group_repository, group_member_repository, user_id, "Shared", co_owner=True)
        group_usage_gateway._set_usage_to_group(other)
    elif kind == "unused":
        other = _team(group_repository, group_member_repository, user_id, "Empty")
    else:
        other = uuid4()
    command = DeleteUserCommand(
        user_id=user_id,
        requesting_user=ADMIN,
        group_decisions={team_id: DeleteOrphanedGroup(), other: HandOverGroup(carol)},
    )

    _refused_without_change(
        use_case,
        command,
        user_repository,
        group_member_repository,
        team_id,
        domain_event_publisher,
        GroupDecisionNotApplicableError,
    )
    assert not group_member_repository.is_member(other, carol)


def test_given_a_used_group_left_without_decision_when_deleting_the_user_then_it_is_still_refused(
    use_case, leaver_with_used_team, user_repository, group_repository, group_member_repository, group_usage_gateway
):
    user_id, team_id = leaver_with_used_team
    other = _team(group_repository, group_member_repository, user_id, "Finance")
    group_usage_gateway._set_usage_to_group(other)

    with pytest.raises(CannotDeleteSoleOwnerOfUsedGroupsException) as refused:
        use_case.execute(
            DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
        )

    assert refused.value.group_names == ("Finance",)
    assert group_repository.get_by_id(team_id) is not None


def test_given_a_group_to_delete_gains_another_owner_meanwhile_when_deleting_the_user_then_it_is_kept(
    use_case,
    leaver_with_used_team,
    user_repository,
    group_repository,
    group_member_repository,
    group_passwords_purge_gateway,
    one_time_link_revocation_gateway,
    user_event_repository,
    monkeypatch,
):
    """Its passwords now belong to someone else too: the decision no longer holds."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    revoke = one_time_link_revocation_gateway.revoke_all_for_user

    def promoted_meanwhile(principal_id):
        group_member_repository.add_member(team_id, carol, is_owner=True)
        return revoke(principal_id)

    monkeypatch.setattr(one_time_link_revocation_gateway, "revoke_all_for_user", promoted_meanwhile)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
    )

    assert user_repository.get_by_id(user_id) is None
    assert group_repository.get_by_id(team_id) is not None
    assert group_member_repository.is_owner(team_id, carol)
    assert team_id not in {group_id for group_id, _ in group_passwords_purge_gateway.purged}
    assert user_event_repository.events[0]["event_data"]["deleted_groups"] == []


def test_given_a_deletion_decision_when_deleting_the_user_then_a_last_purge_runs_once_the_group_is_gone(
    use_case, leaver_with_used_team, group_repository, group_passwords_purge_gateway, monkeypatch
):
    """A password created in it meanwhile would otherwise outlive the group."""
    user_id, team_id = leaver_with_used_team
    group_present_at_each_purge = []
    purge = group_passwords_purge_gateway.purge_group_passwords

    def recording_purge(group_id, deleted_by_principal_id):
        if group_id == team_id:
            group_present_at_each_purge.append(group_repository.get_by_id(team_id) is not None)
        return purge(group_id, deleted_by_principal_id)

    monkeypatch.setattr(group_passwords_purge_gateway, "purge_group_passwords", recording_purge)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
    )

    assert group_present_at_each_purge == [True, False]


def test_given_the_last_purge_of_a_deleted_group_fails_when_deleting_the_user_then_the_deletion_still_completes(
    use_case, leaver_with_used_team, user_repository, group_passwords_purge_gateway, monkeypatch, caplog
):
    user_id, team_id = leaver_with_used_team
    team_purges = []
    purge = group_passwords_purge_gateway.purge_group_passwords

    def failing_second_team_purge(group_id, deleted_by_principal_id):
        if group_id == team_id:
            team_purges.append(group_id)
            if len(team_purges) == 2:
                raise RuntimeError("storage hiccup")
        return purge(group_id, deleted_by_principal_id)

    monkeypatch.setattr(group_passwords_purge_gateway, "purge_group_passwords", failing_second_team_purge)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
    )

    assert user_repository.get_by_id(user_id) is None
    assert "Could not purge a deleted group again" in caplog.text


def test_given_the_new_owner_leaves_during_the_hand_over_when_deleting_the_user_then_it_stops_before_removing_them(
    use_case, leaver_with_used_team, user_repository, group_member_repository, domain_event_publisher, monkeypatch
):
    """Removing the last owner then would leave a group holding passwords without any owner."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    group_member_repository.add_member(team_id, carol, is_owner=False)

    def left_meanwhile(group_id, principal_id):
        group_member_repository.remove_member(group_id, principal_id)
        return False

    monkeypatch.setattr(group_member_repository, "promote_to_owner", left_meanwhile)

    with pytest.raises(GroupHandOverFailedError):
        use_case.execute(
            DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
        )

    assert user_repository.get_by_id(user_id) is not None
    assert group_member_repository.is_owner(team_id, user_id)
    assert domain_event_publisher.get_published_events_of_type(OwnerAddedToGroupEvent) == []


def test_given_the_new_owner_was_promoted_meanwhile_when_handing_over_then_no_second_promotion_is_recorded(
    use_case, leaver_with_used_team, user_repository, group_member_repository, domain_event_publisher, monkeypatch
):
    """Someone else already made them owner and recorded it, as AddOwnerToGroupUseCase would."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    group_member_repository.add_member(team_id, carol, is_owner=False)
    promote = group_member_repository.promote_to_owner

    def promoted_meanwhile(group_id, principal_id):
        promote(group_id, principal_id)
        return False

    monkeypatch.setattr(group_member_repository, "promote_to_owner", promoted_meanwhile)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
    )

    assert user_repository.get_by_id(user_id) is None
    assert group_member_repository.is_owner(team_id, carol)
    assert domain_event_publisher.get_published_events_of_type(OwnerAddedToGroupEvent) == []


def test_given_a_deleted_group_with_other_members_when_deleting_the_user_then_their_unreadable_links_are_revoked(
    use_case, leaver_with_used_team, user_repository, group_member_repository, one_time_link_revocation_gateway
):
    """They lose the passwords shared with the group, as when leaving it."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    group_member_repository.add_member(team_id, carol, is_owner=False)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
    )

    assert one_time_link_revocation_gateway.unreadable_revoked_for == [carol]


def test_given_revoking_a_member_s_links_fails_when_deleting_the_user_then_the_deletion_still_completes(
    use_case,
    leaver_with_used_team,
    user_repository,
    group_member_repository,
    one_time_link_revocation_gateway,
    monkeypatch,
    caplog,
):
    user_id, team_id = leaver_with_used_team
    group_member_repository.add_member(team_id, _colleague(user_repository), is_owner=False)

    def failing(principal_id):
        raise RuntimeError("storage hiccup")

    monkeypatch.setattr(one_time_link_revocation_gateway, "revoke_unreadable_for_user", failing)

    use_case.execute(
        DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: DeleteOrphanedGroup()})
    )

    assert user_repository.get_by_id(user_id) is None
    assert "Could not revoke one-time links" in caplog.text


def test_given_the_new_owner_leaves_after_the_hand_over_when_deleting_the_user_then_the_leaver_stays_its_owner(
    use_case,
    leaver_with_used_team,
    user_repository,
    group_member_repository,
    one_time_link_revocation_gateway,
    group_passwords_purge_gateway,
    monkeypatch,
):
    """Removing them then would leave a group holding passwords without any owner: the admin decides again."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    revoke = one_time_link_revocation_gateway.revoke_all_for_user

    def left_meanwhile(principal_id):
        group_member_repository.remove_member(team_id, carol)
        return revoke(principal_id)

    monkeypatch.setattr(one_time_link_revocation_gateway, "revoke_all_for_user", left_meanwhile)

    with pytest.raises(CannotDeleteSoleOwnerOfUsedGroupsException) as refused:
        use_case.execute(
            DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
        )

    assert refused.value.group_names == ("Payroll",)
    assert user_repository.get_by_id(user_id) is not None
    assert group_member_repository.is_owner(team_id, user_id)
    # Refused before anything is destroyed: their personal space is intact for the retry.
    assert group_passwords_purge_gateway.purged == []


def test_given_the_new_owner_is_added_meanwhile_when_handing_over_then_they_stay_owner_even_if_history_fails(
    use_case,
    leaver_with_used_team,
    user_repository,
    group_member_repository,
    group_event_repository,
    monkeypatch,
):
    """Adding them never sets a lower role than owner, whatever happened since the membership check."""
    user_id, team_id = leaver_with_used_team
    carol = _colleague(user_repository)
    is_member = group_member_repository.is_member

    def promoted_right_after_the_check(group_id, principal_id):
        member = is_member(group_id, principal_id)
        if principal_id == carol:
            group_member_repository.add_member(team_id, carol, is_owner=True)
        return member

    monkeypatch.setattr(group_member_repository, "is_member", promoted_right_after_the_check)

    def failing_history(**kwargs):
        raise RuntimeError("storage hiccup")

    monkeypatch.setattr(group_event_repository, "append_event", failing_history)

    with pytest.raises(RuntimeError):
        use_case.execute(
            DeleteUserCommand(user_id=user_id, requesting_user=ADMIN, group_decisions={team_id: HandOverGroup(carol)})
        )

    assert group_member_repository.is_owner(team_id, carol)


def test_given_two_groups_to_delete_when_removing_the_second_fails_then_the_first_was_purged_again(
    use_case,
    user_with_personal_space,
    group_repository,
    group_member_repository,
    group_usage_gateway,
    group_passwords_purge_gateway,
    monkeypatch,
):
    """A retry no longer sees a removed group, so its last purge cannot wait for the others."""
    user_id, _ = user_with_personal_space
    finance = _team(group_repository, group_member_repository, user_id, "Finance")
    payroll = _team(group_repository, group_member_repository, user_id, "Payroll")
    for group_id in (finance, payroll):
        group_usage_gateway._set_usage_to_group(group_id)
    delete_group = group_repository.delete_group

    def failing_on_payroll(group_id):
        if group_id == payroll:
            raise RuntimeError("storage hiccup")
        return delete_group(group_id)

    monkeypatch.setattr(group_repository, "delete_group", failing_on_payroll)

    with pytest.raises(RuntimeError):
        use_case.execute(
            DeleteUserCommand(
                user_id=user_id,
                requesting_user=ADMIN,
                group_decisions={finance: DeleteOrphanedGroup(), payroll: DeleteOrphanedGroup()},
            )
        )

    assert [group_id for group_id, _ in group_passwords_purge_gateway.purged].count(finance) == 2
