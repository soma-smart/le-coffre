from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from password_management_context.application.commands import (
    ConsumeOneTimeLinkCommand,
    CreateOneTimeLinkCommand,
    ListMyOneTimeLinksCommand,
    ListOneTimeLinksForAdminCommand,
    RevokeAllOneTimeLinksForUserCommand,
    RevokeOneTimeLinkCommand,
    RevokeOneTimeLinkForAdminCommand,
    RevokeUnreadableOneTimeLinksForCreatorCommand,
)
from password_management_context.application.services import (
    OneTimeLinkAuditAssembler,
    PasswordOwnershipService,
    PasswordReadAccessService,
    UnreadableOneTimeLinkSweeper,
)
from password_management_context.application.use_cases import (
    ConsumeOneTimeLinkUseCase,
    CreateOneTimeLinkUseCase,
    ListMyOneTimeLinksUseCase,
    ListOneTimeLinksForAdminUseCase,
    RevokeAllOneTimeLinksForUserUseCase,
    RevokeOneTimeLinkForAdminUseCase,
    RevokeOneTimeLinkUseCase,
    RevokeUnreadableOneTimeLinksForCreatorUseCase,
)
from password_management_context.domain.entities import Password
from password_management_context.domain.exceptions import (
    NotPasswordOwnerError,
    OneTimeLinkNotFoundError,
    OneTimeLinkRevokedError,
)
from password_management_context.domain.value_objects import OneTimeLinkRevocationReason, PasswordPermission
from shared_kernel.adapters.primary.exceptions import NotAdminError
from shared_kernel.domain.entities import AuthenticatedUser
from shared_kernel.domain.value_objects import ADMIN_ROLE
from tests.shared_kernel.fakes import FakeTimeGateway

from ..fakes import (
    FakeUserInfoGateway,
)

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

ALICE = UUID("00000000-0000-0000-0000-0000000000a1")
BOB = UUID("00000000-0000-0000-0000-0000000000a2")
GROUP_ID = UUID("00000000-0000-0000-0000-0000000000b1")
PASSWORD_ID = UUID("00000000-0000-0000-0000-0000000000c1")
OTHER_GROUP_ID = UUID("00000000-0000-0000-0000-0000000000b2")
OTHER_PASSWORD_ID = UUID("00000000-0000-0000-0000-0000000000c2")

ADMIN = AuthenticatedUser(user_id=UUID("00000000-0000-0000-0000-0000000000f1"), roles=[ADMIN_ROLE])
PLAIN_USER = AuthenticatedUser(user_id=ALICE, roles=[])


@pytest.fixture
def time_gateway():
    return FakeTimeGateway(fixed_time=T0)


@pytest.fixture
def user_info_gateway():
    return FakeUserInfoGateway()


@pytest.fixture
def audit_assembler(password_repository, password_permissions_repository, user_info_gateway):
    return OneTimeLinkAuditAssembler(password_repository, password_permissions_repository, user_info_gateway)


@pytest.fixture
def owned_password(password_repository, password_permissions_repository, group_access_gateway):
    """A password owned by GROUP_ID, which Alice owns."""
    password = Password.create(id=PASSWORD_ID, name="Prod DB", encrypted_value="encrypted(s3cret)")
    password_repository.save(password)
    password_permissions_repository.set_owner(GROUP_ID, PASSWORD_ID)
    group_access_gateway.set_group_owner(GROUP_ID, ALICE)
    return password


@pytest.fixture
def ownership_service(password_repository, password_permissions_repository, group_access_gateway):
    return PasswordOwnershipService(password_repository, password_permissions_repository, group_access_gateway)


@pytest.fixture
def create_use_case(
    one_time_link_repository, ownership_service, password_event_repository, time_gateway, one_time_link_sweeper
):
    return CreateOneTimeLinkUseCase(
        one_time_link_repository, ownership_service, password_event_repository, time_gateway, one_time_link_sweeper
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
def admin_list_use_case(one_time_link_repository, audit_assembler, time_gateway, one_time_link_sweeper):
    return ListOneTimeLinksForAdminUseCase(
        one_time_link_repository, audit_assembler, time_gateway, one_time_link_sweeper
    )


@pytest.fixture
def my_list_use_case(
    one_time_link_repository, audit_assembler, time_gateway, password_read_access_service, one_time_link_sweeper
):
    return ListMyOneTimeLinksUseCase(
        one_time_link_repository, audit_assembler, time_gateway, password_read_access_service, one_time_link_sweeper
    )


@pytest.fixture
def admin_revoke_use_case(one_time_link_repository, time_gateway):
    return RevokeOneTimeLinkForAdminUseCase(one_time_link_repository, time_gateway)


@pytest.fixture
def admin_revoke_all_use_case(one_time_link_repository, time_gateway):
    return RevokeAllOneTimeLinksForUserUseCase(one_time_link_repository, time_gateway)


@pytest.fixture
def revoke_unreadable_use_case(one_time_link_repository, one_time_link_sweeper, time_gateway):
    return RevokeUnreadableOneTimeLinksForCreatorUseCase(one_time_link_repository, one_time_link_sweeper, time_gateway)


@pytest.fixture
def revoke_use_case(one_time_link_repository, ownership_service, time_gateway):
    return RevokeOneTimeLinkUseCase(one_time_link_repository, ownership_service, time_gateway)


def _issue(create_use_case, user_id=ALICE, password_id=PASSWORD_ID):
    return create_use_case.execute(CreateOneTimeLinkCommand(password_id=password_id, requesting_principal_id=user_id))


# ── Admin listing ─────────────────────────────────────────────────────


def test_non_admin_cannot_list_every_link(admin_list_use_case):
    with pytest.raises(NotAdminError):
        admin_list_use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=PLAIN_USER))


def test_admin_listing_spans_every_password_and_names_the_issuer_and_group(
    create_use_case, admin_list_use_case, user_info_gateway, owned_password
):
    user_info_gateway.set_user_display_name(ALICE, "Alice Martin")
    user_info_gateway.set_group_name(GROUP_ID, "Platform team")
    _issue(create_use_case)

    result = admin_list_use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=ADMIN))

    assert result.total == 1
    # The display name, not the email: the tables identify people the way the
    # rest of the app does.
    assert result.links[0].created_by_display_name == "Alice Martin"
    assert result.links[0].password_name == "Prod DB"
    assert result.links[0].group_name == "Platform team"


def test_admin_listing_hides_spent_links_unless_asked(
    create_use_case, consume_use_case, admin_list_use_case, owned_password
):
    consume_use_case.execute(ConsumeOneTimeLinkCommand(token=_issue(create_use_case).token))

    active_only = admin_list_use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=ADMIN))
    assert active_only.links == []

    with_history = admin_list_use_case.execute(
        ListOneTimeLinksForAdminCommand(requesting_user=ADMIN, include_inactive=True)
    )
    assert len(with_history.links) == 1


def test_admin_listing_reports_a_deleted_password_without_a_name(
    create_use_case, admin_list_use_case, password_repository, owned_password
):
    """The link outlives its password, so the row must still render."""
    _issue(create_use_case)
    password_repository.delete(PASSWORD_ID)

    result = admin_list_use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=ADMIN))

    assert result.links[0].password_name is None


# ── Personal listing ──────────────────────────────────────────────────


def test_my_listing_returns_only_my_own_links(create_use_case, my_list_use_case, group_access_gateway, owned_password):
    group_access_gateway.set_group_owner(GROUP_ID, BOB)
    _issue(create_use_case, user_id=ALICE)
    _issue(create_use_case, user_id=BOB)

    result = my_list_use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE))

    assert len(result.links) == 1
    assert result.links[0].created_by_principal_id == ALICE
    assert result.total == 1


def test_personal_listing_still_names_the_owning_group(
    create_use_case, my_list_use_case, user_info_gateway, owned_password
):
    """The group matters on both tables: it says who else can reach the secret."""
    user_info_gateway.set_group_name(GROUP_ID, "Platform team")
    _issue(create_use_case, user_id=ALICE)

    result = my_list_use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE))

    assert result.links[0].group_name == "Platform team"
    # No issuer on the personal table: there is only one, and it is the reader.
    assert result.links[0].created_by_display_name is None


def test_my_listing_hides_the_names_of_a_password_i_can_no_longer_read(
    create_use_case, my_list_use_case, admin_list_use_case, user_info_gateway, group_access_gateway, owned_password
):
    """Renamed after I left, the password and its group must not show up under their new names."""
    user_info_gateway.set_group_name(GROUP_ID, "Platform team")
    _issue(create_use_case, user_id=ALICE)
    group_access_gateway._group_owners[GROUP_ID].discard(ALICE)

    (mine,) = my_list_use_case.execute(
        ListMyOneTimeLinksCommand(requesting_principal_id=ALICE, include_inactive=True)
    ).links
    (seen_by_admin,) = admin_list_use_case.execute(
        ListOneTimeLinksForAdminCommand(requesting_user=ADMIN, include_inactive=True)
    ).links

    assert mine.password_name is None
    assert mine.group_name is None
    assert seen_by_admin.password_name == "Prod DB"
    assert seen_by_admin.group_name == "Platform team"


def test_my_listing_resolves_access_in_bulk_and_once_per_group(
    create_use_case,
    one_time_link_repository,
    audit_assembler,
    time_gateway,
    password_repository,
    password_permissions_repository,
    group_access_gateway,
    owned_password,
):
    """A page holds up to 200 links: access must not cost queries per row."""
    for index in range(3):
        password_id = uuid4()
        password_repository.save(Password.create(id=password_id, name=f"DB {index}", encrypted_value="encrypted(x)"))
        password_permissions_repository.set_owner(GROUP_ID, password_id)
        _issue(create_use_case, user_id=ALICE, password_id=password_id)
    permissions = CountingPermissionsRepository(password_permissions_repository)
    groups = CountingGroupAccessGateway(group_access_gateway)
    read_access = PasswordReadAccessService(permissions, groups)
    use_case = ListMyOneTimeLinksUseCase(
        one_time_link_repository,
        audit_assembler,
        time_gateway,
        read_access,
        UnreadableOneTimeLinkSweeper(one_time_link_repository, read_access),
    )

    use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE))

    assert permissions.single_lookups == 0
    assert groups.lookups_per_group == {GROUP_ID: 1}


class CountingPermissionsRepository:
    def __init__(self, inner):
        self._inner = inner
        self.single_lookups = 0

    def list_all_permissions_for(self, password_id):
        self.single_lookups += 1
        return self._inner.list_all_permissions_for(password_id)

    def list_all_permissions_for_bulk(self, password_ids):
        return self._inner.list_all_permissions_for_bulk(password_ids)


class CountingGroupAccessGateway:
    def __init__(self, inner):
        self._inner = inner
        self.lookups_per_group: dict[UUID, int] = {}

    def is_principal_owner_of_group(self, principal_id, group_id):
        self.lookups_per_group[group_id] = self.lookups_per_group.get(group_id, 0) + 1
        return self._inner.is_principal_owner_of_group(principal_id, group_id)

    def is_principal_member_of_group(self, principal_id, group_id):
        return self._inner.is_principal_member_of_group(principal_id, group_id)


# ── Admin revocation ──────────────────────────────────────────────────


def test_non_admin_cannot_revoke_someone_elses_link(admin_revoke_use_case):
    with pytest.raises(NotAdminError):
        admin_revoke_use_case.execute(RevokeOneTimeLinkForAdminCommand(link_id=uuid4(), requesting_user=PLAIN_USER))


def test_admin_revokes_a_link_they_do_not_own(create_use_case, admin_revoke_use_case, consume_use_case, owned_password):
    created = _issue(create_use_case)

    admin_revoke_use_case.execute(RevokeOneTimeLinkForAdminCommand(link_id=created.id, requesting_user=ADMIN))

    with pytest.raises(OneTimeLinkRevokedError):
        consume_use_case.execute(ConsumeOneTimeLinkCommand(token=created.token))


def test_admin_revoking_an_already_read_link_is_refused(
    create_use_case, consume_use_case, admin_revoke_use_case, one_time_link_repository, owned_password
):
    created = _issue(create_use_case)
    consume_use_case.execute(ConsumeOneTimeLinkCommand(token=created.token))

    with pytest.raises(OneTimeLinkNotFoundError):
        admin_revoke_use_case.execute(RevokeOneTimeLinkForAdminCommand(link_id=created.id, requesting_user=ADMIN))

    # The read timestamp is audit data and must survive the attempt.
    assert one_time_link_repository.storage[created.id].read_at == T0


# ── Bulk revocation ───────────────────────────────────────────────────


def test_non_admin_cannot_bulk_revoke(admin_revoke_all_use_case):
    with pytest.raises(NotAdminError):
        admin_revoke_all_use_case.execute(
            RevokeAllOneTimeLinksForUserCommand(target_user_id=ALICE, requesting_user=PLAIN_USER)
        )


def test_bulk_revocation_cuts_only_the_targeted_users_live_links(
    create_use_case,
    consume_use_case,
    admin_revoke_all_use_case,
    one_time_link_repository,
    group_access_gateway,
    owned_password,
):
    group_access_gateway.set_group_owner(GROUP_ID, BOB)
    alice_live = _issue(create_use_case, user_id=ALICE)
    alice_read = _issue(create_use_case, user_id=ALICE)
    consume_use_case.execute(ConsumeOneTimeLinkCommand(token=alice_read.token))
    bob_live = _issue(create_use_case, user_id=BOB)

    revoked = admin_revoke_all_use_case.execute(
        RevokeAllOneTimeLinksForUserCommand(target_user_id=ALICE, requesting_user=ADMIN)
    )

    assert revoked == 1
    assert one_time_link_repository.storage[alice_live.id].is_revoked()
    # An already-read link keeps its trail rather than being marked revoked.
    assert one_time_link_repository.storage[alice_read.id].read_at == T0
    assert not one_time_link_repository.storage[alice_read.id].is_revoked()
    assert not one_time_link_repository.storage[bob_live.id].is_revoked()


# ── Leaving a group ───────────────────────────────────────────────────


@pytest.fixture
def other_owned_password(password_repository, password_permissions_repository, group_access_gateway):
    """A second password, owned by OTHER_GROUP_ID, which Alice also owns."""
    password = Password.create(id=OTHER_PASSWORD_ID, name="Staging DB", encrypted_value="encrypted(other)")
    password_repository.save(password)
    password_permissions_repository.set_owner(OTHER_GROUP_ID, OTHER_PASSWORD_ID)
    group_access_gateway.set_group_owner(OTHER_GROUP_ID, ALICE)
    return password


def test_revoking_unreadable_links_cuts_only_the_live_links_the_creator_can_no_longer_read(
    create_use_case,
    consume_use_case,
    revoke_unreadable_use_case,
    one_time_link_repository,
    group_access_gateway,
    owned_password,
    other_owned_password,
):
    group_access_gateway.set_group_owner(GROUP_ID, BOB)
    lost = _issue(create_use_case, user_id=ALICE)
    already_read = _issue(create_use_case, user_id=ALICE)
    consume_use_case.execute(ConsumeOneTimeLinkCommand(token=already_read.token))
    still_readable = _issue(create_use_case, user_id=ALICE, password_id=OTHER_PASSWORD_ID)
    bobs = _issue(create_use_case, user_id=BOB)
    group_access_gateway._group_owners[GROUP_ID].discard(ALICE)

    revoked = revoke_unreadable_use_case.execute(RevokeUnreadableOneTimeLinksForCreatorCommand(creator_id=ALICE))

    assert revoked == 1
    assert one_time_link_repository.storage[lost.id].is_revoked()
    assert (
        one_time_link_repository.storage[lost.id].revocation_reason == OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS
    )
    assert not one_time_link_repository.storage[already_read.id].is_revoked()
    assert not one_time_link_repository.storage[still_readable.id].is_revoked()
    assert not one_time_link_repository.storage[bobs.id].is_revoked()


def test_revoking_unreadable_links_spares_a_password_still_read_through_a_share(
    create_use_case,
    revoke_unreadable_use_case,
    one_time_link_repository,
    group_access_gateway,
    password_permissions_repository,
    owned_password,
):
    created = _issue(create_use_case, user_id=ALICE)
    group_access_gateway._group_owners[GROUP_ID].discard(ALICE)
    password_permissions_repository.grant_access(OTHER_GROUP_ID, PASSWORD_ID, PasswordPermission.READ)
    group_access_gateway.add_group_member(OTHER_GROUP_ID, ALICE)

    revoked = revoke_unreadable_use_case.execute(RevokeUnreadableOneTimeLinksForCreatorCommand(creator_id=ALICE))

    assert revoked == 0
    assert not one_time_link_repository.storage[created.id].is_revoked()


def test_revoking_unreadable_links_still_cuts_one_when_a_link_is_issued_meanwhile(
    create_use_case,
    revoke_unreadable_use_case,
    one_time_link_repository,
    group_access_gateway,
    time_gateway,
    owned_password,
    other_owned_password,
):
    lost = _issue(create_use_case, user_id=ALICE)
    group_access_gateway._group_owners[GROUP_ID].discard(ALICE)
    count_before_issuing = one_time_link_repository.count_for_creator

    def _count_then_issue(*args, **kwargs):
        count = count_before_issuing(*args, **kwargs)
        time_gateway.set_current_time(T0 + timedelta(seconds=1))
        _issue(create_use_case, user_id=ALICE, password_id=OTHER_PASSWORD_ID)
        return count

    one_time_link_repository.count_for_creator = _count_then_issue

    revoke_unreadable_use_case.execute(RevokeUnreadableOneTimeLinksForCreatorCommand(creator_id=ALICE))

    assert one_time_link_repository.storage[lost.id].is_revoked()


def test_my_listing_says_a_link_was_revoked_because_i_lost_access(
    create_use_case, revoke_unreadable_use_case, my_list_use_case, group_access_gateway, owned_password
):
    _issue(create_use_case, user_id=ALICE)
    group_access_gateway._group_owners[GROUP_ID].discard(ALICE)
    revoke_unreadable_use_case.execute(RevokeUnreadableOneTimeLinksForCreatorCommand(creator_id=ALICE))

    result = my_list_use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE, include_inactive=True))

    assert result.links[0].revocation_reason == "creator_lost_access"


def test_my_listing_does_not_say_why_a_link_was_revoked_after_i_lost_access(
    create_use_case, my_list_use_case, one_time_link_repository, group_access_gateway, owned_password
):
    created = _issue(create_use_case, user_id=ALICE)
    group_access_gateway._group_owners[GROUP_ID].discard(ALICE)
    one_time_link_repository.revoke_active_for_password(PASSWORD_ID, T0, OneTimeLinkRevocationReason.SECRET_CHANGED)

    result = my_list_use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE, include_inactive=True))

    (item,) = result.links
    assert item.id == created.id
    assert item.revocation_reason is None


# ── The rule this feature exists for ──────────────────────────────────


def test_issuer_can_revoke_their_own_link_after_losing_ownership(
    create_use_case, revoke_use_case, one_time_link_repository, group_access_gateway, owned_password
):
    """Someone leaves a team and loses ownership of the password. They must still
    be able to cut the link they handed out, or it outlives their access with no
    way for them to stop it."""
    created = _issue(create_use_case, user_id=ALICE)
    group_access_gateway._group_owners[GROUP_ID].discard(ALICE)

    revoke_use_case.execute(RevokeOneTimeLinkCommand(link_id=created.id, requesting_principal_id=ALICE))

    assert one_time_link_repository.storage[created.id].is_revoked()
    # A hand-made revocation needs no explanation in the listings.
    assert one_time_link_repository.storage[created.id].revocation_reason is None


def test_a_stranger_still_cannot_revoke_someone_elses_link(create_use_case, revoke_use_case, owned_password):
    created = _issue(create_use_case, user_id=ALICE)

    with pytest.raises(NotPasswordOwnerError):
        revoke_use_case.execute(RevokeOneTimeLinkCommand(link_id=created.id, requesting_principal_id=BOB))


def test_expired_links_drop_out_of_both_listings(
    create_use_case, admin_list_use_case, my_list_use_case, time_gateway, owned_password
):
    create_use_case.execute(
        CreateOneTimeLinkCommand(password_id=PASSWORD_ID, requesting_principal_id=ALICE, lifetime_seconds=600)
    )
    time_gateway.set_current_time(T0 + timedelta(seconds=601))

    assert admin_list_use_case.execute(ListOneTimeLinksForAdminCommand(requesting_user=ADMIN)).links == []
    assert my_list_use_case.execute(ListMyOneTimeLinksCommand(requesting_principal_id=ALICE)).links == []
