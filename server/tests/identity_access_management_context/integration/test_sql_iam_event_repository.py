from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from identity_access_management_context.adapters.secondary.sql.model.iam_event import IamEventTable
from identity_access_management_context.domain.events import (
    OwnerAddedToGroupEvent,
    OwnerDemotedToMemberEvent,
    ServiceAccountCreatedEvent,
    ServiceAccountRevokedEvent,
    ServiceAccountsListedEvent,
    ServiceAccountTokenRotatedEvent,
    UserAddedToGroupEvent,
    UserRemovedFromGroupEvent,
)

PARIS_SUMMER = timezone(timedelta(hours=2))


def _append(repository, event_type: str, group_id):
    repository.append_event(
        event_id=uuid4(),
        event_type=event_type,
        occurred_on=datetime.now(timezone.utc),
        actor_principal_id=uuid4(),
        event_data={"group_id": str(group_id), "user_id": str(uuid4())},
    )


def test_given_membership_events_when_listing_then_returns_all_known_event_types(
    sql_iam_event_repository,
):
    group_id = uuid4()

    for event_type in [
        "UserAddedToGroupEvent",
        "OwnerAddedToGroupEvent",
        "UserRemovedFromGroupEvent",
        "OwnerDemotedToMemberEvent",
    ]:
        _append(sql_iam_event_repository, event_type, group_id)

    events = sql_iam_event_repository.list_events(group_id)

    assert {event["event_type"] for event in events} == {
        "UserAddedToGroupEvent",
        "OwnerAddedToGroupEvent",
        "UserRemovedFromGroupEvent",
        "OwnerDemotedToMemberEvent",
    }


def test_given_unrelated_iam_event_when_listing_group_events_then_it_is_excluded(
    sql_iam_event_repository,
):
    group_id = uuid4()
    _append(sql_iam_event_repository, "OwnerDemotedToMemberEvent", group_id)
    # Not a group-membership event type — must never leak into group history.
    sql_iam_event_repository.append_event(
        event_id=uuid4(),
        event_type="UserCreatedEvent",
        occurred_on=datetime.now(timezone.utc),
        actor_principal_id=uuid4(),
        event_data={"group_id": str(group_id)},
    )

    events = sql_iam_event_repository.list_events(group_id)

    assert [event["event_type"] for event in events] == ["OwnerDemotedToMemberEvent"]


def test_given_service_account_events_when_listing_group_events_then_the_lifecycle_of_its_accounts_is_included(
    sql_iam_event_repository, sql_service_account_event_repository
):
    group_id, other_group_id, account_id, owner_id = uuid4(), uuid4(), uuid4(), uuid4()
    lifecycle = [
        ServiceAccountCreatedEvent,
        ServiceAccountTokenRotatedEvent,
        ServiceAccountRevokedEvent,
    ]
    sql_service_account_event_repository.extend(
        [
            *(
                event_class(
                    event_id=uuid4(),
                    occurred_on=datetime.now(timezone.utc),
                    actor_principal_id=owner_id,
                    service_account_id=account_id,
                    service_account_name="nightly-deploy",
                    group_id=gid,
                    group_name="Platform",
                )
                for event_class in lifecycle
                for gid in (group_id, other_group_id)
            ),
            # A listing records a read, once per opening of the dialog: never history.
            ServiceAccountsListedEvent(
                event_id=uuid4(), occurred_on=datetime.now(timezone.utc), actor_principal_id=owner_id, group_id=group_id
            ),
        ]
    )

    events = sql_iam_event_repository.list_events(group_id)

    assert sorted(event["event_type"] for event in events) == sorted(cls.__name__ for cls in lifecycle)
    for event in events:
        assert event["actor_principal_id"] == str(owner_id)
        assert event["event_data"]["service_account_name"] == "nightly-deploy"
        assert event["event_data"]["group_id"] == str(group_id)


def test_given_an_aware_timestamp_when_appending_then_it_is_stored_as_naive_utc(sql_iam_event_repository, session):
    event_id = uuid4()
    sql_iam_event_repository.append_event(
        event_id=event_id,
        event_type="TokenAuthenticationFailedEvent",
        occurred_on=datetime(2026, 1, 1, 14, 0, tzinfo=timezone(timedelta(hours=2))),
        actor_principal_id=None,
        event_data={"reason": "unknown_token", "client_ip": "203.0.113.7"},
    )

    row = session.get(IamEventTable, event_id)
    assert row.occurred_on == datetime(2026, 1, 1, 12, 0)
    assert row.actor_principal_id is None


def _append_at(repository, group_id, occurred_on):
    repository.append_event(
        event_id=uuid4(),
        event_type="UserAddedToGroupEvent",
        occurred_on=occurred_on,
        actor_principal_id=uuid4(),
        event_data={"group_id": str(group_id), "user_id": str(uuid4())},
    )


def test_given_a_stored_event_when_listing_then_its_date_carries_utc(sql_iam_event_repository):
    """Without its offset, the front reads a stored UTC date as local time: an hour or two off."""
    group_id = uuid4()
    _append_at(sql_iam_event_repository, group_id, datetime(2026, 1, 1, 14, 0, tzinfo=PARIS_SUMMER))

    (event,) = sql_iam_event_repository.list_events(group_id)

    occurred_on = datetime.fromisoformat(event["occurred_on"])
    assert occurred_on.utcoffset() == timedelta(0)
    assert occurred_on == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def test_given_aware_bounds_when_filtering_then_they_are_compared_in_utc(sql_iam_event_repository):
    group_id = uuid4()
    _append_at(sql_iam_event_repository, group_id, datetime(2026, 1, 1, 12, 0, tzinfo=UTC))

    # 13:30+02:00 is 11:30 UTC, before the event: compared as a wall clock, it would come after it.
    events = sql_iam_event_repository.list_events(
        group_id, start_date=datetime(2026, 1, 1, 13, 30, tzinfo=PARIS_SUMMER)
    )

    assert len(events) == 1


@pytest.mark.parametrize(
    ("event_class", "author"),
    [
        (UserAddedToGroupEvent, "added_by_user_id"),
        (OwnerAddedToGroupEvent, "added_by_user_id"),
        (UserRemovedFromGroupEvent, "removed_by_user_id"),
        (OwnerDemotedToMemberEvent, "demoted_by_user_id"),
    ],
)
def test_given_no_timestamp_when_creating_a_membership_event_then_it_is_dated_in_utc(event_class, author):
    event = event_class(group_id=uuid4(), user_id=uuid4(), **{author: uuid4()})

    assert event.occurred_on.utcoffset() == timedelta(0)
