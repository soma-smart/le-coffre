from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from password_management_context.application.commands import PurgeGroupPasswordsCommand
from password_management_context.application.use_cases import PurgeGroupPasswordsUseCase
from password_management_context.domain.entities import OneTimeLink, Password
from password_management_context.domain.exceptions import PasswordNotFoundError
from password_management_context.domain.value_objects import (
    OneTimeLinkLifetime,
    OneTimeLinkToken,
    PasswordPermission,
)

GROUP_ID = UUID("11111111-1111-1111-1111-111111111111")
OTHER_GROUP_ID = UUID("22222222-2222-2222-2222-222222222222")
ADMIN_ID = UUID("33333333-3333-3333-3333-333333333333")
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


@pytest.fixture
def use_case(password_repository, password_permissions_repository, one_time_link_repository, password_event_repository):
    return PurgeGroupPasswordsUseCase(
        password_repository, password_permissions_repository, one_time_link_repository, password_event_repository
    )


@pytest.fixture
def owned(password_repository, password_permissions_repository):
    def own(group_id: UUID, name: str = "db") -> UUID:
        password = Password(id=uuid4(), name=name, encrypted_value="encrypted", folder="default")
        password_repository.save(password)
        password_repository.set_owner_for_password(password.id, group_id)
        password_permissions_repository.set_owner(group_id, password.id)
        return password.id

    return own


def _link(one_time_link_repository, password_id: UUID) -> None:
    one_time_link_repository.add(
        OneTimeLink.create(
            password_id=password_id,
            created_by_principal_id=uuid4(),
            token=OneTimeLinkToken.generate(),
            lifetime=OneTimeLinkLifetime.default(),
            now=NOW,
        )
    )


def _purge(use_case, group_id: UUID = GROUP_ID) -> int:
    return use_case.execute(PurgeGroupPasswordsCommand(group_id=group_id, deleted_by_principal_id=ADMIN_ID))


def test_given_a_group_with_passwords_when_purging_then_only_its_passwords_are_deleted(
    use_case, owned, password_repository
):
    first, second = owned(GROUP_ID), owned(GROUP_ID)
    kept = owned(OTHER_GROUP_ID)

    assert _purge(use_case) == 2

    for password_id in (first, second):
        with pytest.raises(PasswordNotFoundError):
            password_repository.get_by_id(password_id)
    assert password_repository.get_by_id(kept).id == kept


def test_given_a_password_shared_with_another_group_when_purging_then_the_share_goes_too(
    use_case, owned, password_permissions_repository
):
    password_id = owned(GROUP_ID)
    password_permissions_repository.grant_access(OTHER_GROUP_ID, password_id, PasswordPermission.READ)

    _purge(use_case)

    assert password_permissions_repository.list_all_permissions_for(password_id) == {}
    assert not password_permissions_repository.has_any_password_for_group(OTHER_GROUP_ID)


def test_given_one_time_links_when_purging_then_those_on_the_group_passwords_are_deleted(
    use_case, owned, one_time_link_repository
):
    password_id = owned(GROUP_ID)
    kept = owned(OTHER_GROUP_ID)
    _link(one_time_link_repository, password_id)
    _link(one_time_link_repository, kept)

    _purge(use_case)

    assert one_time_link_repository.list_for_password(password_id, limit=10) == []
    assert len(one_time_link_repository.list_for_password(kept, limit=10)) == 1


def test_given_a_share_the_group_received_when_purging_then_it_is_removed(
    use_case, owned, password_permissions_repository, password_repository
):
    """The group is about to go: a share pointing at it would outlive it."""
    received = owned(OTHER_GROUP_ID)
    password_permissions_repository.grant_access(GROUP_ID, received, PasswordPermission.READ)

    _purge(use_case)

    assert GROUP_ID not in password_permissions_repository.list_all_permissions_for(received)
    assert password_repository.get_by_id(received).id == received


def test_given_passwords_when_purging_then_each_deletion_is_recorded(use_case, owned, password_event_repository):
    password_ids = {owned(GROUP_ID), owned(GROUP_ID)}

    _purge(use_case)

    deleted = [event for event in password_event_repository.events if event["event_type"] == "PasswordDeletedEvent"]
    assert {event["password_id"] for event in deleted} == password_ids
    assert {event["actor_principal_id"] for event in deleted} == {ADMIN_ID}


def test_given_a_purge_interrupted_after_the_passwords_went_when_purging_again_then_it_finishes(
    use_case, owned, password_repository, password_permissions_repository, one_time_link_repository
):
    password_id = owned(GROUP_ID)
    password_permissions_repository.grant_access(OTHER_GROUP_ID, password_id, PasswordPermission.READ)
    _link(one_time_link_repository, password_id)
    password_repository.delete_many([password_id])

    _purge(use_case)

    assert password_permissions_repository.list_all_permissions_for(password_id) == {}
    assert one_time_link_repository.list_for_password(password_id, limit=10) == []


def test_given_a_password_created_during_a_purge_when_purging_again_then_it_is_deleted_and_recorded(
    use_case, owned, password_repository, one_time_link_repository, password_event_repository, monkeypatch
):
    """The purge reads the passwords first: one created after that read is left whole for the next pass."""
    owned(GROUP_ID)
    created_meanwhile: list[UUID] = []
    delete_for_password = one_time_link_repository.delete_for_password

    def creating_one_meanwhile(password_id: UUID) -> None:
        if not created_meanwhile:
            created_meanwhile.append(owned(GROUP_ID))
        delete_for_password(password_id)

    monkeypatch.setattr(one_time_link_repository, "delete_for_password", creating_one_meanwhile)
    _purge(use_case)
    monkeypatch.setattr(one_time_link_repository, "delete_for_password", delete_for_password)

    assert _purge(use_case) == 1
    with pytest.raises(PasswordNotFoundError):
        password_repository.get_by_id(created_meanwhile[0])
    deleted = {event["password_id"] for event in password_event_repository.events}
    assert created_meanwhile[0] in deleted


def test_given_a_group_without_passwords_when_purging_then_nothing_happens(use_case, password_event_repository):
    assert _purge(use_case) == 0
    assert password_event_repository.events == []


def test_given_recording_a_deletion_failed_when_purging_again_then_every_deletion_is_recorded_once(
    use_case, owned, password_event_repository, monkeypatch
):
    first, second = owned(GROUP_ID), owned(GROUP_ID)
    append_event = password_event_repository.append_event

    def failing_on_the_second(**kwargs):
        if password_event_repository.events:
            raise RuntimeError("storage hiccup")
        append_event(**kwargs)

    monkeypatch.setattr(password_event_repository, "append_event", failing_on_the_second)
    with pytest.raises(RuntimeError):
        _purge(use_case)
    monkeypatch.setattr(password_event_repository, "append_event", append_event)

    _purge(use_case)

    assert sorted(event["password_id"] for event in password_event_repository.events) == sorted([first, second])
