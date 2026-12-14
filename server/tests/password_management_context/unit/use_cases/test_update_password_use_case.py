from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from password_management_context.application.commands import UpdatePasswordCommand
from password_management_context.application.use_cases import UpdatePasswordUseCase
from password_management_context.domain.entities import OneTimeLink, Password
from password_management_context.domain.exceptions import (
    NotPasswordOwnerError,
    PasswordNotFoundError,
)
from password_management_context.domain.value_objects import (
    OneTimeLinkLifetime,
    OneTimeLinkRevocationReason,
    OneTimeLinkToken,
)
from tests.fakes import FakeDomainEventPublisher
from tests.shared_kernel.fakes import FakeTimeGateway

from ..conftest import NOW
from ..fakes import (
    FakeGroupAccessGateway,
    FakeOneTimeLinkRepository,
    FakePasswordEncryptionGateway,
    FakePasswordEventRepository,
    FakePasswordPermissionsRepository,
    FakePasswordRepository,
)

PASSWORD_ID = UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5")
REQUESTER_ID = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e5")
GROUP_ID = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e6")


@pytest.fixture
def use_case(
    password_repository: FakePasswordRepository,
    password_encryption_gateway: FakePasswordEncryptionGateway,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    domain_event_publisher: FakeDomainEventPublisher,
    password_event_repository: FakePasswordEventRepository,
    one_time_link_repository: FakeOneTimeLinkRepository,
    time_gateway: FakeTimeGateway,
):
    return UpdatePasswordUseCase(
        password_repository,
        password_encryption_gateway,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        one_time_link_repository,
        time_gateway,
    )


@pytest.fixture
def stored_password(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    original = Password(
        id=PASSWORD_ID,
        name="original",
        encrypted_value="encrypted(original)",
        folder="folder",
        login="original_login",
        url="original_url",
    )
    password_repository.save(original)
    password_permissions_repository.set_owner(GROUP_ID, PASSWORD_ID)
    group_access_gateway.set_group_owner(GROUP_ID, REQUESTER_ID)
    return original


def test_given_updated_name_and_password_when_updating_password_should_persist_changes(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
):
    requester_id = UUID("1d742e0e-bb76-4728-83ef-8d546d7c62e5")
    group_id = UUID("2d742e0e-bb76-4728-83ef-8d546d7c62e6")
    original_password = Password(
        id=UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5"),
        name="original",
        encrypted_value="encrypted(original)",
        folder="folder",
    )
    password_repository.save(original_password)
    # Set group as owner and user as owner of group
    password_permissions_repository.set_owner(group_id, original_password.id)
    group_access_gateway.set_group_owner(group_id, requester_id)

    updated_password = UpdatePasswordCommand(
        requester_id=requester_id,
        id=original_password.id,
        name="updated",
        password="updated",
        folder="folder",
    )

    use_case.execute(new_password=updated_password)

    assert password_repository.get_by_id(original_password.id).name == "updated"
    assert password_repository.get_by_id(original_password.id).encrypted_value == "encrypted(updated)"


def test_given_updated_fields_when_updating_password_should_persist_changes(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    stored_password: Password,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="updated",
        password="updated",
        folder="folder",
        login="updated_login",
        url="updated_url",
    )

    use_case.execute(new_password=command)

    saved = password_repository.get_by_id(PASSWORD_ID)
    assert saved.name == "updated"
    assert saved.encrypted_value == "encrypted(updated)"
    assert saved.login == "updated_login"
    assert saved.url == "updated_url"


def test_given_null_login_when_updating_password_should_clear_login(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    stored_password: Password,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="original",
        password="original",
        login=None,
    )

    use_case.execute(new_password=command)

    assert password_repository.get_by_id(PASSWORD_ID).login is None


def test_given_empty_login_when_updating_password_should_clear_login(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    stored_password: Password,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="original",
        password="original",
        login="",
    )

    use_case.execute(new_password=command)

    assert password_repository.get_by_id(PASSWORD_ID).login is None


def test_given_null_url_when_updating_password_should_clear_url(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    stored_password: Password,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="original",
        password="original",
        url=None,
    )

    use_case.execute(new_password=command)

    assert password_repository.get_by_id(PASSWORD_ID).url is None


def test_given_empty_url_when_updating_password_should_clear_url(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    stored_password: Password,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="original",
        password="original",
        url="",
    )

    use_case.execute(new_password=command)

    assert password_repository.get_by_id(PASSWORD_ID).url is None


def test_given_null_folder_when_updating_password_should_set_folder_to_default(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    stored_password: Password,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="original",
        password="original",
        folder=None,
    )

    use_case.execute(new_password=command)

    assert password_repository.get_by_id(PASSWORD_ID).folder == "default"


@pytest.mark.parametrize(("folder", "expected"), [("   ", "default"), ("  Work ", "Work")])
def test_given_folder_with_surrounding_spaces_when_updating_password_should_store_it_trimmed(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    stored_password: Password,
    folder: str,
    expected: str,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="original",
        password="original",
        folder=folder,
    )

    use_case.execute(new_password=command)

    assert password_repository.get_by_id(PASSWORD_ID).folder == expected


def test_given_same_values_when_updating_password_should_not_persist_nor_emit_event(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
    password_event_repository: FakePasswordEventRepository,
    stored_password: Password,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="original",
        password="original",
        folder="folder",
        login="original_login",
        url="original_url",
    )

    use_case.execute(new_password=command)

    assert password_repository.update_count == 0
    assert len(password_event_repository.events) == 0


def test_given_non_existing_password_when_updating_password_should_raise_password_not_found(
    use_case: UpdatePasswordUseCase,
):
    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e5"),
        name="original",
        password="original",
    )

    with pytest.raises(PasswordNotFoundError):
        use_case.execute(command)


def test_given_no_access_when_updating_password_should_raise_not_password_owner_error(
    use_case: UpdatePasswordUseCase,
    password_repository: FakePasswordRepository,
):
    password = Password(
        id=PASSWORD_ID,
        name="original",
        encrypted_value="encrypted(original)",
        folder="folder",
    )
    password_repository.save(password)

    command = UpdatePasswordCommand(
        requester_id=REQUESTER_ID,
        id=PASSWORD_ID,
        name="updated",
        password="updated",
    )

    with pytest.raises(NotPasswordOwnerError):
        use_case.execute(new_password=command)


# ── One-time links ────────────────────────────────────────────────────


class SaltedPasswordEncryptionGateway(FakePasswordEncryptionGateway):
    """Like the real cipher: the same value never encrypts twice to the same text."""

    def encrypt(self, password: str) -> str:
        return f"{super().encrypt(password)}#{uuid4().hex}"

    def decrypt(self, ciphertext: str) -> str:
        return super().decrypt(ciphertext.split("#")[0])


def _link(repository: FakeOneTimeLinkRepository, lifetime_seconds: int = 3600) -> OneTimeLink:
    link = OneTimeLink.create(
        password_id=PASSWORD_ID,
        created_by_principal_id=REQUESTER_ID,
        token=OneTimeLinkToken.generate(),
        lifetime=OneTimeLinkLifetime(seconds=lifetime_seconds),
        now=NOW - timedelta(seconds=lifetime_seconds // 2),
    )
    repository.add(link)
    return link


def _update(
    use_case: UpdatePasswordUseCase,
    name: str = "original",
    password: str | None = None,
    keep_one_time_links: bool = False,
) -> None:
    use_case.execute(
        UpdatePasswordCommand(
            requester_id=REQUESTER_ID,
            id=PASSWORD_ID,
            name=name,
            password=password,
            folder="folder",
            login="original_login",
            url="original_url",
            keep_one_time_links=keep_one_time_links,
        )
    )


def test_given_a_new_secret_when_updating_password_should_revoke_its_active_links(
    use_case: UpdatePasswordUseCase,
    one_time_link_repository: FakeOneTimeLinkRepository,
    stored_password: Password,
):
    link = _link(one_time_link_repository)

    _update(use_case, password="rotated")

    assert link.is_revoked()
    assert link.revocation_reason == OneTimeLinkRevocationReason.SECRET_CHANGED


def test_given_keep_one_time_links_when_updating_the_secret_should_leave_links_active_and_record_it(
    use_case: UpdatePasswordUseCase,
    one_time_link_repository: FakeOneTimeLinkRepository,
    password_event_repository: FakePasswordEventRepository,
    stored_password: Password,
):
    link = _link(one_time_link_repository)

    _update(use_case, password="rotated", keep_one_time_links=True)

    assert not link.is_revoked()
    assert password_event_repository.events[-1]["event_data"]["one_time_links_kept"] is True


def test_given_a_new_secret_without_keeping_links_when_updating_should_record_that_none_were_kept(
    use_case: UpdatePasswordUseCase,
    one_time_link_repository: FakeOneTimeLinkRepository,
    password_event_repository: FakePasswordEventRepository,
    stored_password: Password,
):
    _link(one_time_link_repository)

    _update(use_case, password="rotated")

    assert password_event_repository.events[-1]["event_data"]["one_time_links_kept"] is False


def test_given_keep_one_time_links_and_only_a_new_name_when_updating_should_not_record_kept_links(
    use_case: UpdatePasswordUseCase,
    one_time_link_repository: FakeOneTimeLinkRepository,
    password_event_repository: FakePasswordEventRepository,
    stored_password: Password,
):
    """Nothing was at stake: the links would have survived a rename anyway."""
    link = _link(one_time_link_repository)

    _update(use_case, name="renamed", keep_one_time_links=True)

    assert not link.is_revoked()
    assert password_event_repository.events[-1]["event_data"]["one_time_links_kept"] is False


def test_given_a_new_secret_when_updating_password_should_leave_read_and_expired_links_untouched(
    use_case: UpdatePasswordUseCase,
    one_time_link_repository: FakeOneTimeLinkRepository,
    stored_password: Password,
):
    read_link = _link(one_time_link_repository)
    read_link.mark_read(NOW - timedelta(seconds=1))
    expired_link = _link(one_time_link_repository)
    expired_link.expires_at = NOW - timedelta(seconds=1)

    _update(use_case, password="rotated")

    assert not read_link.is_revoked()
    assert not expired_link.is_revoked()


def test_given_only_a_new_name_when_updating_password_should_keep_its_links(
    use_case: UpdatePasswordUseCase,
    one_time_link_repository: FakeOneTimeLinkRepository,
    stored_password: Password,
):
    link = _link(one_time_link_repository)

    _update(use_case, name="renamed")

    assert not link.is_revoked()


def test_given_the_same_secret_with_a_salted_cipher_when_updating_should_keep_links_and_emit_nothing(
    password_repository: FakePasswordRepository,
    password_permissions_repository: FakePasswordPermissionsRepository,
    group_access_gateway: FakeGroupAccessGateway,
    domain_event_publisher: FakeDomainEventPublisher,
    password_event_repository: FakePasswordEventRepository,
    one_time_link_repository: FakeOneTimeLinkRepository,
    time_gateway: FakeTimeGateway,
    stored_password: Password,
):
    """Re-sending the current secret is not a change, even though it encrypts differently."""
    use_case = UpdatePasswordUseCase(
        password_repository,
        SaltedPasswordEncryptionGateway(),
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        one_time_link_repository,
        time_gateway,
    )
    link = _link(one_time_link_repository)

    _update(use_case, password="original")

    assert not link.is_revoked()
    assert password_repository.update_count == 0
    assert password_event_repository.events == []
