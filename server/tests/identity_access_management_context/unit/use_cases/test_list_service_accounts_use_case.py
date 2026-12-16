from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from identity_access_management_context.application.commands import (
    CreateServiceAccountCommand,
    ListServiceAccountsCommand,
)
from identity_access_management_context.application.use_cases import (
    CreateServiceAccountUseCase,
    ListServiceAccountsUseCase,
)
from identity_access_management_context.domain.entities import Group, ServiceAccount, User
from identity_access_management_context.domain.events import ServiceAccountTokenRotatedEvent
from identity_access_management_context.domain.exceptions import UserNotOwnerOfGroupException
from identity_access_management_context.domain.value_objects import TokenCredential
from shared_kernel.domain.entities import AuthenticatedUser

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
LATER = datetime(2026, 2, 1, 12, 0, 0, tzinfo=UTC)
GROUP_ID = UUID("00000000-0000-0000-0000-0000000000b1")
OWNER_ID = UUID("00000000-0000-0000-0000-0000000000a1")
MEMBER_ID = UUID("00000000-0000-0000-0000-0000000000a2")

MAX_ACTIVE = 3
INACTIVITY = timedelta(days=180)


@pytest.fixture
def owner():
    return AuthenticatedUser(user_id=OWNER_ID, roles=[])


@pytest.fixture
def groups(group_repository, group_member_repository, user_repository):
    group_repository.save_group(Group(id=GROUP_ID, name="Team", is_personal=False))
    group_member_repository.add_member(GROUP_ID, OWNER_ID, is_owner=True)
    group_member_repository.add_member(GROUP_ID, MEMBER_ID, is_owner=False)
    user_repository.save(User(id=OWNER_ID, username="owner", email="owner@example.com", name="Ada Owner"))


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
        max_active_accounts=MAX_ACTIVE,
    )


@pytest.fixture
def build_use_case(
    service_account_repository,
    token_credential_record_repository,
    service_account_permission_service,
    event_publisher,
    service_account_event_repository,
    time_provider,
    user_repository,
    group_repository,
    group_member_repository,
):
    def build(inactivity: timedelta = INACTIVITY):
        return ListServiceAccountsUseCase(
            service_account_repository,
            token_credential_record_repository,
            service_account_permission_service,
            event_publisher,
            service_account_event_repository,
            time_provider,
            user_repository,
            group_repository,
            group_member_repository,
            MAX_ACTIVE,
            int(inactivity.total_seconds()),
        )

    return build


@pytest.fixture
def use_case(build_use_case):
    return build_use_case()


def created_token_hash(created) -> str:
    return TokenCredential(value=created.token).hash


def _list(use_case, user, group_id=GROUP_ID):
    return use_case.execute(ListServiceAccountsCommand(requesting_user=user, group_id=group_id))


def test_given_an_account_when_listing_then_the_creation_facts_come_from_the_event(
    create_use_case, use_case, owner, groups
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly"))

    summary = _list(use_case, owner).items[0]

    assert summary.name == "nightly"
    assert summary.created_at == NOW
    assert summary.created_by_principal_id == OWNER_ID
    assert summary.created_by_user_name == "Ada Owner"
    assert summary.revoked_at is None
    assert summary.last_rotated_at is None
    assert summary.last_used_at is None


def test_given_a_used_and_rotated_account_when_listing_then_its_last_use_and_rotation_show(
    create_use_case, use_case, owner, groups, service_account_repository, service_account_event_repository
):
    created = create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly")
    )
    service_account_event_repository.extend(
        [
            ServiceAccountTokenRotatedEvent(
                event_id=uuid4(),
                occurred_on=LATER,
                actor_principal_id=OWNER_ID,
                service_account_id=created.id,
                service_account_name="nightly",
                group_id=GROUP_ID,
                group_name="Team",
            )
        ]
    )
    service_account_repository.record_use(created.id, LATER)

    summary = _list(use_case, owner).items[0]

    assert (summary.last_rotated_at, summary.last_used_at) == (LATER, LATER)
    assert summary.created_at == NOW, "a rotation is not a creation"


def test_given_a_new_account_when_listing_then_it_tells_when_its_token_expires_if_unused(
    create_use_case, use_case, owner, groups
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly"))

    summary = _list(use_case, owner).items[0]

    assert (summary.expires_if_unused_at, summary.idle_expired) == (NOW + INACTIVITY, False)


def test_given_a_used_account_when_listing_then_its_expiry_counts_from_the_last_use(
    create_use_case, use_case, owner, groups, token_credential_record_repository
):
    created = create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly")
    )
    token_credential_record_repository.touch_last_used(created_token_hash(created), LATER, timedelta(minutes=5))

    summary = _list(use_case, owner).items[0]

    assert summary.expires_if_unused_at == LATER + INACTIVITY


def test_given_an_account_unused_past_the_limit_when_listing_then_it_shows_as_expired(
    create_use_case, use_case, owner, groups, time_provider
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly"))
    time_provider.set_current_time(NOW + INACTIVITY)

    summary = _list(use_case, owner).items[0]

    assert (summary.expires_if_unused_at, summary.idle_expired) == (NOW + INACTIVITY, True)


def test_given_an_undated_token_when_listing_then_its_expiry_counts_from_the_last_rotation(
    create_use_case, use_case, owner, groups, token_credential_record_repository, service_account_event_repository
):
    created = create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly")
    )
    service_account_event_repository.extend([_rotated_by(OWNER_ID, created.id)])
    # As a version that did not date the token issued it.
    token_credential_record_repository.credential_records[0].last_used_at = None

    summary = _list(use_case, owner).items[0]

    assert (summary.expires_if_unused_at, summary.idle_expired) == (LATER + INACTIVITY, False)


def test_given_an_undated_token_without_any_history_when_listing_then_it_shows_as_expired(
    create_use_case, use_case, owner, groups, token_credential_record_repository, service_account_event_repository
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly"))
    token_credential_record_repository.credential_records[0].last_used_at = None
    service_account_event_repository.events.clear()

    summary = _list(use_case, owner).items[0]

    assert summary.idle_expired is True


def test_given_the_limit_turned_off_when_listing_then_no_account_expires(
    create_use_case, build_use_case, owner, groups, time_provider
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly"))
    time_provider.set_current_time(NOW + INACTIVITY)

    summary = _list(build_use_case(inactivity=timedelta(0)), owner).items[0]

    assert (summary.expires_if_unused_at, summary.idle_expired) == (None, False)


def test_given_a_revoked_account_when_listing_then_it_has_no_expiry(
    create_use_case, use_case, owner, groups, service_account_repository, time_provider
):
    created = create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly")
    )
    service_account_repository.revoke([created.id], LATER)
    time_provider.set_current_time(NOW + INACTIVITY)

    summary = _list(use_case, owner).items[0]

    assert (summary.expires_if_unused_at, summary.idle_expired) == (None, False)


def test_given_a_revoked_account_when_listing_then_it_appears_with_its_status(
    create_use_case, use_case, owner, groups, service_account_repository
):
    created = create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly")
    )
    service_account_repository.revoke([created.id], LATER)

    summary = _list(use_case, owner).items[0]

    assert summary.revoked_at == LATER


def test_given_an_account_with_no_creation_event_when_listing_then_it_still_appears(
    use_case, owner, groups, service_account_repository
):
    orphan = ServiceAccount.create(group_id=GROUP_ID, name="orphan")
    service_account_repository.create([orphan])

    summary = _list(use_case, owner).items[0]

    assert summary.name == "orphan"
    assert summary.created_at is None
    assert summary.created_by_principal_id is None
    assert summary.created_by_user_name is None


def test_given_a_deleted_creator_when_listing_then_the_display_name_is_empty(
    create_use_case, use_case, owner, groups, user_repository
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly"))
    user_repository.delete(OWNER_ID)

    summary = _list(use_case, owner).items[0]

    assert summary.created_by_principal_id == OWNER_ID
    assert summary.created_by_user_name is None


def test_given_accounts_with_and_without_creation_events_when_listing_then_undated_sort_last(
    create_use_case, use_case, owner, groups, service_account_repository
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="dated"))
    for name in ("orphan-one", "orphan-two"):
        service_account_repository.create([ServiceAccount.create(group_id=GROUP_ID, name=name)])

    names = [summary.name for summary in _list(use_case, owner).items]

    assert names[0] == "dated"
    assert set(names[1:]) == {"orphan-one", "orphan-two"}


def test_given_a_plain_member_when_listing_then_it_is_refused(use_case, groups):
    with pytest.raises(UserNotOwnerOfGroupException):
        _list(use_case, AuthenticatedUser(user_id=MEMBER_ID, roles=[]))


def test_given_an_admin_who_is_not_an_owner_when_listing_a_group_then_it_is_refused(use_case, groups):
    """Scoped-to-one-group listing requires ownership; admin only widens the unscoped case."""
    with pytest.raises(UserNotOwnerOfGroupException):
        _list(use_case, AuthenticatedUser(user_id=uuid4(), roles=["admin"]))


def test_given_another_groups_account_when_listing_then_it_is_not_included(
    use_case, owner, groups, service_account_repository
):
    service_account_repository.create([ServiceAccount.create(group_id=uuid4(), name="elsewhere")])

    assert _list(use_case, owner).items == ()


def test_given_no_group_when_listing_then_every_owned_group_is_covered(
    create_use_case, use_case, owner, groups, group_repository, group_member_repository, service_account_repository
):
    other_group_id = uuid4()
    group_repository.save_group(Group(id=other_group_id, name="Other", is_personal=False))
    group_member_repository.add_member(other_group_id, OWNER_ID, is_owner=True)
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="here"))
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=other_group_id, name="there"))

    names = {summary.name for summary in _list(use_case, owner, group_id=None).items}

    assert names == {"here", "there"}


def test_given_no_group_when_listing_then_groups_the_caller_only_belongs_to_are_excluded(
    create_use_case, use_case, owner, groups, service_account_repository
):
    """Membership is not management: a plain member must not see the group's credentials."""
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="here"))
    member = AuthenticatedUser(user_id=MEMBER_ID, roles=[])

    assert _list(use_case, member, group_id=None).items == ()


def test_given_no_group_when_an_admin_lists_then_every_group_is_covered(
    create_use_case, use_case, owner, groups, group_repository, service_account_repository
):
    other_group_id = uuid4()
    group_repository.save_group(Group(id=other_group_id, name="Other", is_personal=False))
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="here"))
    service_account_repository.create([ServiceAccount.create(group_id=other_group_id, name="theirs")])
    admin = AuthenticatedUser(user_id=uuid4(), roles=["admin"])

    names = {summary.name for summary in _list(use_case, admin, group_id=None).items}

    assert names == {"here", "theirs"}


def test_given_active_accounts_when_listing_then_the_counters_report_the_cap(create_use_case, use_case, owner, groups):
    for name in ("one", "two"):
        create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name=name))

    response = _list(use_case, owner)

    assert response.active == 2
    assert response.max_active == MAX_ACTIVE


def test_given_a_revoked_account_when_listing_then_it_is_listed_but_not_counted_as_active(
    create_use_case, use_case, owner, groups, service_account_repository
):
    created = create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="nightly")
    )
    service_account_repository.revoke([created.id], LATER)

    response = _list(use_case, owner)

    assert len(response.items) == 1
    assert response.active == 0


def test_given_an_account_with_no_creation_event_when_listing_then_it_still_counts_as_active(
    use_case, owner, groups, service_account_repository
):
    """The counter guards the cap, so it must follow the rows rather than the events."""
    orphan = ServiceAccount.create(group_id=GROUP_ID, name="orphan")
    service_account_repository.create([orphan])

    assert _list(use_case, owner).active == 1


def test_given_no_group_when_listing_then_the_audit_event_names_no_group(
    create_use_case, use_case, owner, groups, service_account_event_repository
):
    create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=GROUP_ID, name="here"))

    _list(use_case, owner, group_id=None)

    event = service_account_event_repository.events[-1]
    assert event["event_type"] == "ServiceAccountsListedEvent"
    assert "group_id" not in event["event_data"]


CO_OWNER_ID = UUID("00000000-0000-0000-0000-0000000000a3")


@pytest.fixture
def account_issued_by_co_owner(create_use_case, groups, group_member_repository):
    group_member_repository.add_member(GROUP_ID, CO_OWNER_ID, is_owner=True)
    co_owner = AuthenticatedUser(user_id=CO_OWNER_ID, roles=[])
    return create_use_case.execute(CreateServiceAccountCommand(requesting_user=co_owner, group_id=GROUP_ID, name="ci"))


def _rotated_by(actor_id, account_id):
    return ServiceAccountTokenRotatedEvent(
        event_id=uuid4(),
        occurred_on=LATER,
        actor_principal_id=actor_id,
        service_account_id=account_id,
        service_account_name="ci",
        group_id=GROUP_ID,
        group_name="Team",
    )


def test_given_the_token_issuer_is_still_an_owner_when_listing_then_the_account_is_not_flagged(
    use_case, owner, account_issued_by_co_owner
):
    assert _list(use_case, owner).items[0].issued_by_former_member is False


def test_given_the_token_issuer_left_the_group_when_listing_then_the_account_is_flagged(
    use_case, owner, account_issued_by_co_owner, group_member_repository
):
    group_member_repository.remove_member(GROUP_ID, CO_OWNER_ID)

    assert _list(use_case, owner).items[0].issued_by_former_member is True


def test_given_a_remaining_owner_renewed_the_token_when_listing_then_the_flag_clears(
    use_case, owner, account_issued_by_co_owner, group_member_repository, service_account_event_repository
):
    group_member_repository.remove_member(GROUP_ID, CO_OWNER_ID)
    service_account_event_repository.extend([_rotated_by(OWNER_ID, account_issued_by_co_owner.id)])

    assert _list(use_case, owner).items[0].issued_by_former_member is False


def test_given_the_token_issuer_was_demoted_to_member_when_listing_then_the_account_is_not_flagged(
    use_case, owner, account_issued_by_co_owner, group_member_repository
):
    group_member_repository.remove_member(GROUP_ID, CO_OWNER_ID)
    group_member_repository.add_member(GROUP_ID, CO_OWNER_ID, is_owner=False)

    assert _list(use_case, owner).items[0].issued_by_former_member is False


def test_given_a_revoked_account_whose_issuer_left_when_listing_then_it_is_not_flagged(
    use_case, owner, account_issued_by_co_owner, group_member_repository, service_account_repository
):
    group_member_repository.remove_member(GROUP_ID, CO_OWNER_ID)
    service_account_repository.revoke([account_issued_by_co_owner.id], LATER)

    assert _list(use_case, owner).items[0].issued_by_former_member is False


def test_given_several_groups_when_an_admin_lists_then_issuers_membership_is_read_in_one_query(
    create_use_case, use_case, groups, group_repository, group_member_repository, monkeypatch
):
    other_group_id = uuid4()
    group_repository.save_group(Group(id=other_group_id, name="Other", is_personal=False))
    group_member_repository.add_member(other_group_id, OWNER_ID, is_owner=True)
    owner = AuthenticatedUser(user_id=OWNER_ID, roles=[])
    for group_id in (GROUP_ID, other_group_id):
        create_use_case.execute(CreateServiceAccountCommand(requesting_user=owner, group_id=group_id, name="ci"))
    calls = []
    monkeypatch.setattr(group_member_repository, "get_members", lambda group_id: calls.append("get_members"))
    filter_memberships = group_member_repository.memberships_among
    monkeypatch.setattr(
        group_member_repository,
        "memberships_among",
        lambda pairs: calls.append("memberships_among") or filter_memberships(pairs),
    )

    items = _list(use_case, AuthenticatedUser(user_id=uuid4(), roles=["admin"]), group_id=None).items

    assert [item.issued_by_former_member for item in items] == [False, False]
    assert calls == ["memberships_among"]


def test_given_a_revoked_and_an_active_account_from_the_same_former_member_then_only_the_active_one_is_flagged(
    create_use_case, use_case, owner, account_issued_by_co_owner, group_member_repository, service_account_repository
):
    co_owner = AuthenticatedUser(user_id=CO_OWNER_ID, roles=[])
    active = create_use_case.execute(
        CreateServiceAccountCommand(requesting_user=co_owner, group_id=GROUP_ID, name="deploy")
    )
    group_member_repository.remove_member(GROUP_ID, CO_OWNER_ID)
    service_account_repository.revoke([account_issued_by_co_owner.id], LATER)

    flags = {item.id: item.issued_by_former_member for item in _list(use_case, owner).items}

    assert flags == {active.id: True, account_issued_by_co_owner.id: False}
