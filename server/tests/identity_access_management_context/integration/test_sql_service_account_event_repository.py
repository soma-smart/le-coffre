from datetime import UTC, datetime, timedelta
from functools import partial
from uuid import UUID, uuid4

from identity_access_management_context.domain.events import (
    ServiceAccountCreatedEvent,
    ServiceAccountRevokedEvent,
    ServiceAccountsListedEvent,
    ServiceAccountTokenRotatedEvent,
)
from identity_access_management_context.domain.value_objects import TokenCredential

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def _event(event_class, service_account_id, user_id, name="nightly-backup", occurred_on=NOW, group_id=None):
    return event_class(
        event_id=uuid4(),
        occurred_on=occurred_on,
        actor_principal_id=user_id,
        service_account_id=service_account_id,
        service_account_name=name,
        group_id=group_id or uuid4(),
        group_name="Platform",
    )


_created = partial(_event, ServiceAccountCreatedEvent)
_rotated = partial(_event, ServiceAccountTokenRotatedEvent)


def test_given_a_creation_event_when_reading_facts_back_then_they_round_trip(
    sql_service_account_event_repository, session
):
    account_id, user_id = uuid4(), uuid4()
    sql_service_account_event_repository.extend([_created(account_id, user_id)])
    session.expunge_all()

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.created_by_principal_id == user_id
    assert fact.created_at == NOW


def test_given_a_creation_event_when_reading_facts_back_then_the_timestamp_is_timezone_aware(
    sql_service_account_event_repository, session
):
    """The column is naive, and a naive value reaching the domain is a bug rather than a conversion."""
    account_id = uuid4()
    sql_service_account_event_repository.extend([_created(account_id, uuid4())])
    session.expunge_all()

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.created_at.tzinfo is not None


def test_given_an_account_with_no_creation_event_when_reading_facts_then_its_slot_is_empty(
    sql_service_account_event_repository,
):
    known, unknown = uuid4(), uuid4()
    sql_service_account_event_repository.extend([_created(known, uuid4())])

    facts = sql_service_account_event_repository.get_lifecycle_facts([unknown, known])

    assert facts[0].created_at is None
    assert facts[0].created_by_principal_id is None
    assert facts[1].created_at == NOW


def test_given_several_accounts_when_reading_facts_then_they_come_back_in_the_requested_order(
    sql_service_account_event_repository,
):
    first, second, third = uuid4(), uuid4(), uuid4()
    users = {first: uuid4(), second: uuid4(), third: uuid4()}
    sql_service_account_event_repository.extend([_created(account_id, user) for account_id, user in users.items()])

    facts = sql_service_account_event_repository.get_lifecycle_facts([third, first, second])

    assert [f.created_by_principal_id for f in facts] == [users[third], users[first], users[second]]


def test_given_no_ids_when_reading_facts_then_nothing_is_queried(sql_service_account_event_repository):
    assert sql_service_account_event_repository.get_lifecycle_facts([]) == []


def test_given_other_service_account_events_when_reading_facts_then_only_creations_count(
    sql_service_account_event_repository,
):
    """Revocations and listings share the table; folding them in would misreport who created the account."""
    account_id, creator, revoker = uuid4(), uuid4(), uuid4()
    sql_service_account_event_repository.extend(
        [
            _created(account_id, creator),
            ServiceAccountRevokedEvent(
                event_id=uuid4(),
                occurred_on=NOW,
                actor_principal_id=revoker,
                service_account_id=account_id,
                service_account_name="nightly-backup",
                group_id=uuid4(),
                group_name="Platform",
            ),
            ServiceAccountsListedEvent(event_id=uuid4(), occurred_on=NOW, actor_principal_id=revoker, group_id=uuid4()),
        ]
    )

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.created_by_principal_id == creator


def test_given_stored_events_then_no_token_or_hash_reaches_the_audit_rows(
    sql_service_account_event_repository, session
):
    import json

    from sqlmodel import select

    from identity_access_management_context.adapters.secondary.sql import IamEventTable

    token = TokenCredential.generate()
    sql_service_account_event_repository.extend([_created(uuid4(), uuid4())])
    session.expunge_all()

    rows = session.exec(select(IamEventTable)).all()
    stored = json.dumps([row.event_data for row in rows])

    assert token.value not in stored
    assert token.hash not in stored
    assert "token" not in stored


def test_given_several_rotations_when_reading_facts_then_the_latest_one_dates_the_last_rotation(
    sql_service_account_event_repository, session
):
    account_id, creator = uuid4(), uuid4()
    later = NOW + timedelta(days=2)
    sql_service_account_event_repository.extend(
        [
            _created(account_id, creator),
            _rotated(account_id, uuid4(), occurred_on=later),
            _rotated(account_id, uuid4(), occurred_on=NOW + timedelta(days=1)),
            _rotated(uuid4(), uuid4(), occurred_on=NOW + timedelta(days=3)),
        ]
    )
    session.expunge_all()

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.last_rotated_at == later
    assert fact.last_rotated_at.tzinfo is not None
    assert (fact.created_at, fact.created_by_principal_id) == (NOW, creator), "a rotation is not a creation"


def test_given_an_account_never_rotated_when_reading_facts_then_it_has_no_last_rotation(
    sql_service_account_event_repository,
):
    account_id = uuid4()
    sql_service_account_event_repository.extend([_created(account_id, uuid4())])

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.last_rotated_at is None


def test_given_rotations_when_reading_facts_then_the_latest_rotator_issued_the_token(
    sql_service_account_event_repository, session
):
    account_id, creator, first_rotator, last_rotator = uuid4(), uuid4(), uuid4(), uuid4()
    sql_service_account_event_repository.extend(
        [
            _created(account_id, creator),
            _rotated(account_id, last_rotator, occurred_on=NOW + timedelta(days=2)),
            _rotated(account_id, first_rotator, occurred_on=NOW + timedelta(days=1)),
        ]
    )
    session.expunge_all()

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.token_issued_by_principal_id == last_rotator


def test_given_two_rotations_at_the_same_instant_when_reading_facts_then_the_issuer_is_picked_the_same_way(
    sql_service_account_event_repository, session
):
    account_id, creator, rotator_a, rotator_b = uuid4(), uuid4(), uuid4(), uuid4()
    group_id = uuid4()
    later_id, earlier_id = UUID(int=2), UUID(int=1)
    sql_service_account_event_repository.extend(
        [
            _created(account_id, creator, group_id=group_id),
            *(
                ServiceAccountTokenRotatedEvent(
                    event_id=event_id,
                    occurred_on=NOW + timedelta(days=1),
                    actor_principal_id=actor,
                    service_account_id=account_id,
                    service_account_name="nightly-backup",
                    group_id=group_id,
                    group_name="Platform",
                )
                for event_id, actor in ((earlier_id, rotator_a), (later_id, rotator_b))
            ),
        ]
    )
    session.expunge_all()

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.token_issued_by_principal_id == rotator_b


def test_given_an_account_never_rotated_when_reading_facts_then_its_creator_issued_the_token(
    sql_service_account_event_repository,
):
    account_id, creator = uuid4(), uuid4()
    sql_service_account_event_repository.extend([_created(account_id, creator)])

    (fact,) = sql_service_account_event_repository.get_lifecycle_facts([account_id])

    assert fact.token_issued_by_principal_id == creator
