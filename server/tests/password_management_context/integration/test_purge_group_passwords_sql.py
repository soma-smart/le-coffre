"""The group purge against the real tables, which hold no foreign key to clean up after it."""

from datetime import UTC, datetime
from uuid import uuid4

from password_management_context.adapters.secondary.sql import SqlPasswordEventRepository
from password_management_context.application.commands import PurgeGroupPasswordsCommand
from password_management_context.application.use_cases import PurgeGroupPasswordsUseCase
from password_management_context.domain.entities import OneTimeLink, Password
from password_management_context.domain.value_objects import (
    OneTimeLinkLifetime,
    OneTimeLinkToken,
    PasswordPermission,
)


def test_purging_a_group_leaves_nothing_of_its_passwords_but_their_history(
    session, sql_password_repository, sql_password_permissions_repository, sql_one_time_link_repository
):
    group_id, team_id, admin_id = uuid4(), uuid4(), uuid4()
    owned = Password.create(id=uuid4(), name="db", encrypted_value="encrypted", folder="default")
    kept = Password.create(id=uuid4(), name="wiki", encrypted_value="encrypted", folder="default")
    for password, owner in ((owned, group_id), (kept, team_id)):
        sql_password_repository.save(password)
        sql_password_permissions_repository.set_owner(owner, password.id)
    sql_password_permissions_repository.grant_access(team_id, owned.id, PasswordPermission.READ)
    sql_password_permissions_repository.grant_access(group_id, kept.id, PasswordPermission.READ)
    sql_one_time_link_repository.add(
        OneTimeLink.create(
            password_id=owned.id,
            created_by_principal_id=uuid4(),
            token=OneTimeLinkToken.generate(),
            lifetime=OneTimeLinkLifetime.default(),
            now=datetime.now(UTC),
        )
    )
    event_repository = SqlPasswordEventRepository(session)
    use_case = PurgeGroupPasswordsUseCase(
        sql_password_repository, sql_password_permissions_repository, sql_one_time_link_repository, event_repository
    )

    deleted = use_case.execute(PurgeGroupPasswordsCommand(group_id=group_id, deleted_by_principal_id=admin_id))
    session.expunge_all()

    assert deleted == 1
    assert [password.id for password in sql_password_repository.list_all()] == [kept.id]
    assert sql_password_permissions_repository.list_all_permissions_for(owned.id) == {}
    assert set(sql_password_permissions_repository.list_all_permissions_for(kept.id)) == {team_id}
    assert sql_one_time_link_repository.list_for_password(owned.id, limit=10) == []
    assert [event["event_type"] for event in event_repository.list_events(owned.id)] == ["PasswordDeletedEvent"]
