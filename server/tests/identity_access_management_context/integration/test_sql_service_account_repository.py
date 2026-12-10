from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.dialects import postgresql

from identity_access_management_context.adapters.secondary.sql import (
    PrincipalKind,
    PrincipalTable,
    SqlGroupRepository,
)
from identity_access_management_context.application.gateways import CannotRevokeServiceAccount
from identity_access_management_context.domain.entities import Group, ServiceAccount

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
LATER = datetime(2026, 2, 1, 12, 0, 0, tzinfo=UTC)


def _account(group_id=None, name="nightly-backup"):
    return ServiceAccount.create(group_id=group_id or uuid4(), name=name)


def test_given_an_account_when_read_back_then_its_fields_round_trip(sql_service_account_repository, session):
    account = _account()
    sql_service_account_repository.create([account])
    session.expunge_all()

    (loaded,) = sql_service_account_repository.get_by_ids([account.id])

    assert loaded == account
    assert loaded.is_active


def test_given_a_revoked_account_when_read_back_then_its_timestamp_is_timezone_aware(
    sql_service_account_repository, session
):
    """A naive datetime reaching the domain would raise on any comparison with an aware `now`."""
    account = _account()
    sql_service_account_repository.create([account])
    sql_service_account_repository.revoke([account.id], NOW)
    session.expunge_all()

    (loaded,) = sql_service_account_repository.get_by_ids([account.id])

    assert loaded.revoked_at is not None
    assert loaded.revoked_at.tzinfo is not None
    assert loaded.revoked_at == NOW


def test_given_unknown_ids_when_getting_then_slots_come_back_empty_in_order(sql_service_account_repository):
    account = _account()
    sql_service_account_repository.create([account])
    missing = uuid4()

    result = sql_service_account_repository.get_by_ids([missing, account.id, missing])

    assert [r.id if r else None for r in result] == [None, account.id, None]


def test_given_accounts_in_several_groups_when_listing_then_only_the_groups_own_come_back(
    sql_service_account_repository,
):
    group_id = uuid4()
    mine = [_account(group_id, "a"), _account(group_id, "b")]
    sql_service_account_repository.create([*mine, _account(uuid4(), "elsewhere")])

    listed = list(sql_service_account_repository.list_for_groups((group_id,)))

    assert {a.id for a in listed} == {a.id for a in mine}


def test_given_a_revoked_account_when_listing_then_it_still_comes_back(sql_service_account_repository):
    group_id = uuid4()
    account = _account(group_id)
    sql_service_account_repository.create([account])
    sql_service_account_repository.revoke([account.id], NOW)

    (listed,) = list(sql_service_account_repository.list_for_groups((group_id,)))

    assert not listed.is_active


def test_given_an_already_revoked_account_when_revoking_again_then_the_first_timestamp_stands(
    sql_service_account_repository, session
):
    account = _account()
    sql_service_account_repository.create([account])
    sql_service_account_repository.revoke([account.id], NOW)

    with pytest.raises(CannotRevokeServiceAccount):
        sql_service_account_repository.revoke([account.id], LATER)
    session.expunge_all()

    (loaded,) = sql_service_account_repository.get_by_ids([account.id])
    assert loaded.revoked_at == NOW


def test_given_created_accounts_then_each_is_registered_as_a_service_account_principal(
    sql_service_account_repository, session
):
    accounts = [_account(name="one"), _account(name="two")]

    sql_service_account_repository.create(accounts)

    for account in accounts:
        principal = session.get(PrincipalTable, account.id)
        assert principal is not None
        assert principal.kind == PrincipalKind.SERVICE_ACCOUNT


def test_given_a_use_when_recorded_then_it_reads_back_timezone_aware(sql_service_account_repository, session):
    account = _account()
    sql_service_account_repository.create([account])

    sql_service_account_repository.record_use(account.id, NOW)
    session.expunge_all()

    (loaded,) = sql_service_account_repository.get_by_ids([account.id])
    assert loaded.last_used_at == NOW
    assert loaded.last_used_at.tzinfo is not None


def test_given_a_later_use_already_recorded_when_recording_an_earlier_one_then_the_later_stands(
    sql_service_account_repository, session
):
    """Two requests may finish out of order: the date never moves backwards."""
    account = _account()
    sql_service_account_repository.create([account])
    sql_service_account_repository.record_use(account.id, LATER)

    sql_service_account_repository.record_use(account.id, NOW)
    session.expunge_all()

    (loaded,) = sql_service_account_repository.get_by_ids([account.id])
    assert loaded.last_used_at == LATER


def test_given_a_used_account_when_revoking_then_its_last_use_is_kept(sql_service_account_repository, session):
    account = _account()
    sql_service_account_repository.create([account])
    sql_service_account_repository.record_use(account.id, NOW)

    sql_service_account_repository.revoke([account.id], LATER)
    session.expunge_all()

    (loaded,) = sql_service_account_repository.get_by_ids([account.id])
    assert (loaded.revoked_at, loaded.last_used_at) == (LATER, NOW)


def test_given_other_accounts_when_recording_a_use_then_only_that_account_changes(
    sql_service_account_repository, session
):
    used, other = _account(name="used"), _account(name="other")
    sql_service_account_repository.create([used, other])

    sql_service_account_repository.record_use(used.id, NOW)
    session.expunge_all()

    assert [a.last_used_at for a in sql_service_account_repository.get_by_ids([used.id, other.id])] == [NOW, None]


# count_active_for_update. SQLite ignores FOR UPDATE: the count is checked by running it, and the
# lock by reading the statement compiled for PostgreSQL, where it takes effect.
def _persisted_group(session):
    group_id = uuid4()
    SqlGroupRepository(session).save_group(Group(id=group_id, name="Platform", is_personal=False))
    return group_id


def test_given_active_and_revoked_accounts_when_counting_for_update_then_only_the_groups_active_ones_count(
    sql_service_account_repository, session
):
    group_id = _persisted_group(session)
    revoked = _account(group_id, "revoked")
    sql_service_account_repository.create([_account(group_id, "a"), _account(group_id, "b"), revoked])
    sql_service_account_repository.create([_account(uuid4(), "elsewhere")])
    sql_service_account_repository.revoke([revoked.id], NOW)

    assert sql_service_account_repository.count_active_for_update(group_id) == 2


def test_given_a_group_without_accounts_when_counting_for_update_then_its_row_is_locked(
    sql_service_account_repository, session
):
    """The group row, not the account rows: a group with no active account still has something to lock."""
    group_id = _persisted_group(session)
    statements = []
    event.listen(session, "do_orm_execute", lambda state: statements.append(state.statement))

    assert sql_service_account_repository.count_active_for_update(group_id) == 0

    locking = [
        compiled
        for compiled in (statement.compile(dialect=postgresql.dialect()) for statement in statements)
        if 'FROM "Group"' in str(compiled) and "FOR UPDATE" in str(compiled)
    ]
    assert [list(compiled.params.values()) for compiled in locking] == [[group_id]]
