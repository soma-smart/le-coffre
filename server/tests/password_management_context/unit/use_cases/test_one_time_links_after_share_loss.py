from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from password_management_context.application.commands import (
    ConsumeOneTimeLinkCommand,
    CreateOneTimeLinkCommand,
    ListMyOneTimeLinksCommand,
    ListOneTimeLinksCommand,
    ListOneTimeLinksForAdminCommand,
    ShareResourceCommand,
    UnshareResourceCommand,
    UpdateShareExpirationCommand,
)
from password_management_context.application.services import (
    OneTimeLinkAuditAssembler,
    PasswordReadAccessService,
    UnreadableOneTimeLinkSweeper,
)
from password_management_context.application.use_cases import (
    ConsumeOneTimeLinkUseCase,
    CreateOneTimeLinkUseCase,
    ListMyOneTimeLinksUseCase,
    ListOneTimeLinksForAdminUseCase,
    ListOneTimeLinksUseCase,
    ShareAccessUseCase,
    UnshareAccessUseCase,
    UpdateShareExpirationUseCase,
)
from password_management_context.domain.entities import Password
from password_management_context.domain.entities.one_time_link import MAX_ACTIVE_LINKS_PER_PASSWORD
from password_management_context.domain.exceptions import OneTimeLinkNotFoundError, OneTimeLinkRevokedError
from password_management_context.domain.value_objects import OneTimeLinkRevocationReason, PasswordPermission
from shared_kernel.domain.entities import AuthenticatedUser
from shared_kernel.domain.value_objects import ADMIN_ROLE

from ..conftest import NOW
from ..fakes import FakeUserInfoGateway

ALICE = UUID("00000000-0000-0000-0000-00000000a001")
BOB = UUID("00000000-0000-0000-0000-00000000a002")
OWNER_GROUP_ID = UUID("00000000-0000-0000-0000-00000000b001")
TEAM_GROUP_ID = UUID("00000000-0000-0000-0000-00000000b002")
OTHER_TEAM_GROUP_ID = UUID("00000000-0000-0000-0000-00000000b003")
ADMIN = AuthenticatedUser(user_id=UUID("00000000-0000-0000-0000-00000000f001"), roles=[ADMIN_ROLE])

SHARE_ENDS = NOW + timedelta(hours=1)
AFTER_SHARE_ENDS = NOW + timedelta(hours=2)


@pytest.fixture
def password(password_repository, password_permissions_repository, group_access_gateway) -> Password:
    """Owned by a group of Alice and Bob, and shared until SHARE_ENDS with a team Alice is in."""
    pwd = Password(uuid4(), "prod-db", "encrypted_value", "default")
    password_repository.save(pwd)
    password_permissions_repository.set_owner(OWNER_GROUP_ID, pwd.id)
    group_access_gateway.set_group_owner(OWNER_GROUP_ID, ALICE)
    group_access_gateway.set_group_owner(OWNER_GROUP_ID, BOB)
    password_permissions_repository.grant_access(TEAM_GROUP_ID, pwd.id, PasswordPermission.READ, SHARE_ENDS)
    group_access_gateway.add_group_member(TEAM_GROUP_ID, ALICE)
    return pwd


@pytest.fixture
def create_use_case(
    one_time_link_repository, password_ownership_service, password_event_repository, time_gateway, one_time_link_sweeper
):
    return CreateOneTimeLinkUseCase(
        one_time_link_repository,
        password_ownership_service,
        password_event_repository,
        time_gateway,
        one_time_link_sweeper,
    )


@pytest.fixture
def share_use_case(
    password_repository,
    password_permissions_repository,
    group_access_gateway,
    domain_event_publisher,
    password_event_repository,
    time_gateway,
    one_time_link_sweeper,
):
    return ShareAccessUseCase(
        password_repository,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        time_gateway,
        one_time_link_sweeper,
    )


@pytest.fixture
def unshare_use_case(
    password_repository,
    password_permissions_repository,
    group_access_gateway,
    domain_event_publisher,
    password_event_repository,
    time_gateway,
    one_time_link_sweeper,
):
    return UnshareAccessUseCase(
        password_repository,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        time_gateway,
        one_time_link_sweeper,
    )


@pytest.fixture
def update_use_case(
    password_repository,
    password_permissions_repository,
    group_access_gateway,
    domain_event_publisher,
    password_event_repository,
    time_gateway,
    one_time_link_sweeper,
):
    return UpdateShareExpirationUseCase(
        password_repository,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        time_gateway,
        one_time_link_sweeper,
    )


@pytest.fixture
def consume_use_case(
    one_time_link_repository,
    password_repository,
    password_encryption_gateway,
    password_vault_access_gateway,
    password_event_repository,
    time_gateway,
    password_read_access_service,
    one_time_link_sweeper,
):
    return ConsumeOneTimeLinkUseCase(
        one_time_link_repository,
        password_repository,
        password_encryption_gateway,
        password_vault_access_gateway,
        password_event_repository,
        time_gateway,
        password_read_access_service,
        one_time_link_sweeper,
    )


@pytest.fixture
def audit_assembler(password_repository, password_permissions_repository):
    return OneTimeLinkAuditAssembler(password_repository, password_permissions_repository, FakeUserInfoGateway())


@pytest.fixture
def owner_list_use_case(one_time_link_repository, password_ownership_service, time_gateway, one_time_link_sweeper):
    return ListOneTimeLinksUseCase(
        one_time_link_repository, password_ownership_service, time_gateway, one_time_link_sweeper
    )


@pytest.fixture
def my_list_use_case(
    one_time_link_repository, audit_assembler, time_gateway, password_read_access_service, one_time_link_sweeper
):
    return ListMyOneTimeLinksUseCase(
        one_time_link_repository, audit_assembler, time_gateway, password_read_access_service, one_time_link_sweeper
    )


@pytest.fixture
def admin_list_use_case(one_time_link_repository, audit_assembler, time_gateway, one_time_link_sweeper):
    return ListOneTimeLinksForAdminUseCase(
        one_time_link_repository, audit_assembler, time_gateway, one_time_link_sweeper
    )


def _issue(create_use_case, password, user_id):
    return create_use_case.execute(CreateOneTimeLinkCommand(password_id=password.id, requesting_principal_id=user_id))


@pytest.fixture
def alices_link(create_use_case, group_access_gateway, password):
    """Issued while Alice owned the password; she then left the owners and reads it only through the team share."""
    link = _issue(create_use_case, password, ALICE)
    group_access_gateway._group_owners[OWNER_GROUP_ID].discard(ALICE)
    return link


def _assert_lost_access(one_time_link_repository, link_id):
    stored = one_time_link_repository.storage[link_id]
    assert stored.is_revoked()
    assert stored.revocation_reason == OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS


def test_given_a_link_whose_creator_reads_through_a_share_when_the_share_is_removed_then_the_link_is_revoked(
    unshare_use_case, create_use_case, one_time_link_repository, password, alices_link
):
    bobs_link = _issue(create_use_case, password, BOB)

    unshare_use_case.execute(UnshareResourceCommand(BOB, TEAM_GROUP_ID, password.id))

    _assert_lost_access(one_time_link_repository, alices_link.id)
    assert not one_time_link_repository.storage[bobs_link.id].is_revoked()


def test_given_a_creator_reading_through_another_share_when_one_share_is_removed_then_the_link_stays_active(
    unshare_use_case,
    password_permissions_repository,
    group_access_gateway,
    one_time_link_repository,
    password,
    alices_link,
):
    password_permissions_repository.grant_access(OTHER_TEAM_GROUP_ID, password.id, PasswordPermission.READ)
    group_access_gateway.add_group_member(OTHER_TEAM_GROUP_ID, ALICE)

    unshare_use_case.execute(UnshareResourceCommand(BOB, TEAM_GROUP_ID, password.id))

    assert not one_time_link_repository.storage[alices_link.id].is_revoked()


def test_given_a_lapsed_share_when_it_is_extended_then_the_link_stays_revoked(
    update_use_case, consume_use_case, time_gateway, one_time_link_repository, password, alices_link
):
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    update_use_case.execute(
        UpdateShareExpirationCommand(BOB, TEAM_GROUP_ID, password.id, AFTER_SHARE_ENDS + timedelta(hours=1))
    )

    _assert_lost_access(one_time_link_repository, alices_link.id)
    with pytest.raises(OneTimeLinkRevokedError):
        consume_use_case.execute(ConsumeOneTimeLinkCommand(token=alices_link.token))


def test_given_a_lapsed_share_when_the_password_is_shared_again_then_the_link_stays_revoked(
    share_use_case, time_gateway, one_time_link_repository, password, alices_link
):
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    share_use_case.execute(ShareResourceCommand(BOB, TEAM_GROUP_ID, password.id))

    _assert_lost_access(one_time_link_repository, alices_link.id)


def test_given_a_lapsed_share_when_the_link_is_opened_then_it_is_refused_and_revoked(
    consume_use_case, time_gateway, one_time_link_repository, alices_link
):
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    with pytest.raises(OneTimeLinkNotFoundError):
        consume_use_case.execute(ConsumeOneTimeLinkCommand(token=alices_link.token))

    _assert_lost_access(one_time_link_repository, alices_link.id)
    assert one_time_link_repository.storage[alices_link.id].read_at is None


def test_given_a_lapsed_share_when_the_owner_lists_the_links_then_the_link_shows_revoked(
    owner_list_use_case, time_gateway, password, alices_link
):
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    active = owner_list_use_case.execute(ListOneTimeLinksCommand(password.id, BOB))
    history = owner_list_use_case.execute(ListOneTimeLinksCommand(password.id, BOB, include_inactive=True))

    assert active.links == []
    assert active.active == 0
    (item,) = history.links
    assert item.revocation_reason == OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS


def test_given_a_lapsed_share_when_the_creator_lists_their_links_then_the_link_shows_revoked(
    my_list_use_case, time_gateway, alices_link
):
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    active = my_list_use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE))
    history = my_list_use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE, include_inactive=True))

    assert active.links == []
    assert active.total == 0
    (item,) = history.links
    assert item.id == alices_link.id
    assert item.revocation_reason == OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS


def test_given_a_lapsed_share_when_an_admin_lists_every_link_then_the_link_shows_revoked(
    admin_list_use_case, time_gateway, alices_link
):
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    active = admin_list_use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=ADMIN))
    history = admin_list_use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=ADMIN, include_inactive=True))

    assert active.links == []
    assert active.total == 0
    (item,) = history.links
    assert item.revocation_reason == OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS


def test_given_the_cap_is_filled_by_links_of_a_lapsed_share_when_an_owner_issues_one_then_it_is_created(
    create_use_case, group_access_gateway, time_gateway, one_time_link_repository, password
):
    dead = [_issue(create_use_case, password, ALICE) for _ in range(MAX_ACTIVE_LINKS_PER_PASSWORD)]
    group_access_gateway._group_owners[OWNER_GROUP_ID].discard(ALICE)
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    created = _issue(create_use_case, password, BOB)

    assert created.id in one_time_link_repository.storage
    for link in dead:
        _assert_lost_access(one_time_link_repository, link.id)


class _FailingSweeper:
    def sweep_password(self, password_id, now):
        raise RuntimeError("database unavailable")

    def revoke_unreadable(self, creator_id, password_ids, readable, now):
        raise RuntimeError("database unavailable")


def test_given_the_link_sweep_fails_when_a_share_is_removed_then_the_removal_still_succeeds_and_is_recorded(
    password_repository,
    password_permissions_repository,
    group_access_gateway,
    domain_event_publisher,
    password_event_repository,
    time_gateway,
    password,
    alices_link,
):
    use_case = UnshareAccessUseCase(
        password_repository,
        password_permissions_repository,
        group_access_gateway,
        domain_event_publisher,
        password_event_repository,
        time_gateway,
        _FailingSweeper(),
    )

    use_case.execute(UnshareResourceCommand(BOB, TEAM_GROUP_ID, password.id))

    assert TEAM_GROUP_ID not in password_permissions_repository.list_all_permissions_for(password.id)
    assert [e["event_type"] for e in password_event_repository.events].count("PasswordUnsharedEvent") == 1


def test_given_the_revocation_fails_when_a_link_of_a_lapsed_share_is_opened_then_it_is_still_refused_as_unknown(
    one_time_link_repository,
    password_repository,
    password_encryption_gateway,
    password_vault_access_gateway,
    password_event_repository,
    time_gateway,
    password_read_access_service,
    alices_link,
):
    use_case = ConsumeOneTimeLinkUseCase(
        one_time_link_repository,
        password_repository,
        password_encryption_gateway,
        password_vault_access_gateway,
        password_event_repository,
        time_gateway,
        password_read_access_service,
        _FailingSweeper(),
    )
    time_gateway.set_current_time(AFTER_SHARE_ENDS)

    with pytest.raises(OneTimeLinkNotFoundError):
        use_case.execute(ConsumeOneTimeLinkCommand(token=alices_link.token))

    assert one_time_link_repository.storage[alices_link.id].read_at is None


class _CountingPermissions:
    def __init__(self, inner):
        self._inner = inner
        self.bulk_reads = 0

    def list_all_permissions_for(self, password_id):
        return self._inner.list_all_permissions_for(password_id)

    def list_all_permissions_for_bulk(self, password_ids):
        self.bulk_reads += 1
        return self._inner.list_all_permissions_for_bulk(password_ids)


def test_given_links_of_several_creators_when_an_admin_lists_them_then_permissions_are_read_once(
    create_use_case,
    one_time_link_repository,
    audit_assembler,
    time_gateway,
    password_permissions_repository,
    group_access_gateway,
    password,
):
    carol = UUID("00000000-0000-0000-0000-00000000a003")
    group_access_gateway.set_group_owner(OWNER_GROUP_ID, carol)
    for creator in (ALICE, BOB, carol):
        _issue(create_use_case, password, creator)
    counting = _CountingPermissions(password_permissions_repository)
    sweeper = UnreadableOneTimeLinkSweeper(
        one_time_link_repository, PasswordReadAccessService(counting, group_access_gateway)
    )
    use_case = ListOneTimeLinksForAdminUseCase(one_time_link_repository, audit_assembler, time_gateway, sweeper)

    use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=ADMIN))

    assert counting.bulk_reads == 1
