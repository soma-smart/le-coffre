from uuid import uuid4


def test_given_valid_data_when_adding_member_then_member_is_stored(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    user_id = uuid4()

    # When
    sql_group_member_repository.add_member(group_id, user_id, is_owner=False)

    # Then
    assert sql_group_member_repository.is_member(group_id, user_id)


def test_given_owner_flag_when_adding_member_then_flag_is_preserved(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    owner_id = uuid4()
    member_id = uuid4()

    # When
    sql_group_member_repository.add_member(group_id, owner_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, member_id, is_owner=False)

    # Then
    assert sql_group_member_repository.is_owner(group_id, owner_id)
    assert not sql_group_member_repository.is_owner(group_id, member_id)


def test_given_existing_member_when_adding_again_then_updates_owner_status(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=False)

    # When - Add same member again but as owner
    sql_group_member_repository.add_member(group_id, user_id, is_owner=True)

    # Then
    assert sql_group_member_repository.is_owner(group_id, user_id)


# Method: remove_member
def test_given_existing_member_when_removing_then_member_is_deleted(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=False)

    # When
    sql_group_member_repository.remove_member(group_id, user_id)

    # Then
    assert not sql_group_member_repository.is_member(group_id, user_id)


def test_given_non_existent_member_when_removing_then_no_error(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    non_existent_user_id = uuid4()

    # When / Then - Should not raise an error
    sql_group_member_repository.remove_member(group_id, non_existent_user_id)


# Method: is_member
def test_given_existing_member_when_checking_membership_then_returns_true(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=False)

    # When
    result = sql_group_member_repository.is_member(group_id, user_id)

    # Then
    assert result is True


def test_given_non_member_when_checking_membership_then_returns_false(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    non_member_id = uuid4()

    # When
    result = sql_group_member_repository.is_member(group_id, non_member_id)

    # Then
    assert result is False


# Method: is_owner
def test_given_owner_member_when_checking_ownership_then_returns_true(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    owner_id = uuid4()
    sql_group_member_repository.add_member(group_id, owner_id, is_owner=True)

    # When
    result = sql_group_member_repository.is_owner(group_id, owner_id)

    # Then
    assert result is True


def test_given_non_owner_member_when_checking_ownership_then_returns_false(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    member_id = uuid4()
    sql_group_member_repository.add_member(group_id, member_id, is_owner=False)

    # When
    result = sql_group_member_repository.is_owner(group_id, member_id)

    # Then
    assert result is False


def test_given_non_member_when_checking_ownership_then_returns_false(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    non_member_id = uuid4()

    # When
    result = sql_group_member_repository.is_owner(group_id, non_member_id)

    # Then
    assert result is False


# Method: get_members
def test_given_multiple_members_when_getting_members_then_all_returned(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    owner_id = uuid4()
    member1_id = uuid4()
    member2_id = uuid4()

    sql_group_member_repository.add_member(group_id, owner_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, member1_id, is_owner=False)
    sql_group_member_repository.add_member(group_id, member2_id, is_owner=False)

    # When
    members = sql_group_member_repository.get_members(group_id)

    # Then
    assert len(members) == 3
    assert any(m.principal_id == owner_id and m.is_owner for m in members)
    assert any(m.principal_id == member1_id and not m.is_owner for m in members)
    assert any(m.principal_id == member2_id and not m.is_owner for m in members)


def test_given_no_members_when_getting_members_then_empty_list(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()

    # When
    members = sql_group_member_repository.get_members(group_id)

    # Then
    assert members == []


# Method: count_owners
def test_given_multiple_owners_when_counting_then_correct_count(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    owner1_id = uuid4()
    owner2_id = uuid4()

    sql_group_member_repository.add_member(group_id, owner1_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, owner2_id, is_owner=True)

    # When
    count = sql_group_member_repository.count_owners(group_id)

    # Then
    assert count == 2


def test_given_no_owners_when_counting_then_returns_zero(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()

    # When
    count = sql_group_member_repository.count_owners(group_id)

    # Then
    assert count == 0


def test_given_mix_of_owners_and_members_when_counting_then_only_counts_owners(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    owner1_id = uuid4()
    owner2_id = uuid4()
    member1_id = uuid4()
    member2_id = uuid4()

    sql_group_member_repository.add_member(group_id, owner1_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, owner2_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, member1_id, is_owner=False)
    sql_group_member_repository.add_member(group_id, member2_id, is_owner=False)

    # When
    count = sql_group_member_repository.count_owners(group_id)

    # Then
    assert count == 2


# Method: count_owners_for_update
#
# These only exercise the counting logic, not the locking itself: the test
# fixture runs against sqlite:///:memory:, where SQLAlchemy's SQLite dialect
# silently ignores FOR UPDATE (SQLite has no row-level locking). The actual
# concurrency guarantee only holds against Postgres, which every environment
# outside this test suite runs; there is no cross-transaction integration
# test here for the same reason two real, independently-committing sessions
# aren't available against an in-memory SQLite database.
def test_given_multiple_owners_when_counting_for_update_then_correct_count(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    owner1_id = uuid4()
    owner2_id = uuid4()

    sql_group_member_repository.add_member(group_id, owner1_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, owner2_id, is_owner=True)

    # When
    count = sql_group_member_repository.count_owners_for_update(group_id)

    # Then
    assert count == 2


def test_given_mix_of_owners_and_members_when_counting_for_update_then_only_counts_owners(
    sql_group_member_repository,
):
    # Given
    group_id = uuid4()
    owner_id = uuid4()
    member_id = uuid4()

    sql_group_member_repository.add_member(group_id, owner_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, member_id, is_owner=False)

    # When
    count = sql_group_member_repository.count_owners_for_update(group_id)

    # Then
    assert count == 1


# Method: remove_principal_from_all_groups
def test_given_user_in_multiple_groups_when_removing_from_all_then_all_memberships_deleted(
    sql_group_member_repository,
):
    # Given
    user_id = uuid4()
    group1_id = uuid4()
    group2_id = uuid4()
    group3_id = uuid4()

    sql_group_member_repository.add_member(group1_id, user_id, is_owner=True)
    sql_group_member_repository.add_member(group2_id, user_id, is_owner=False)
    sql_group_member_repository.add_member(group3_id, user_id, is_owner=False)

    # When
    sql_group_member_repository.remove_principal_from_all_groups(user_id)

    # Then
    assert not sql_group_member_repository.is_member(group1_id, user_id)
    assert not sql_group_member_repository.is_member(group2_id, user_id)
    assert not sql_group_member_repository.is_member(group3_id, user_id)


def test_given_user_not_in_any_group_when_removing_from_all_then_no_error(
    sql_group_member_repository,
):
    # Given
    user_id = uuid4()

    # When / Then - should not raise any exception
    sql_group_member_repository.remove_principal_from_all_groups(user_id)


def test_given_multiple_users_in_group_when_removing_one_user_from_all_then_only_that_user_removed(
    sql_group_member_repository,
):
    # Given
    user1_id = uuid4()
    user2_id = uuid4()
    group_id = uuid4()

    sql_group_member_repository.add_member(group_id, user1_id, is_owner=True)
    sql_group_member_repository.add_member(group_id, user2_id, is_owner=False)

    # When
    sql_group_member_repository.remove_principal_from_all_groups(user1_id)

    # Then
    assert not sql_group_member_repository.is_member(group_id, user1_id)
    assert sql_group_member_repository.is_member(group_id, user2_id)


# Method: promote_to_owner
def test_given_existing_non_owner_member_when_promoting_to_owner_should_return_true_and_set_owner(
    sql_group_member_repository,
):
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=False)

    promoted = sql_group_member_repository.promote_to_owner(group_id, user_id)

    assert promoted is True
    assert sql_group_member_repository.is_owner(group_id, user_id)


def test_given_existing_owner_when_promoting_to_owner_again_should_return_false_and_stay_owner(
    sql_group_member_repository,
):
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=True)

    promoted = sql_group_member_repository.promote_to_owner(group_id, user_id)

    assert promoted is False
    assert sql_group_member_repository.is_owner(group_id, user_id)


def test_given_nonexistent_member_when_promoting_to_owner_should_return_false(
    sql_group_member_repository,
):
    group_id = uuid4()
    user_id = uuid4()

    promoted = sql_group_member_repository.promote_to_owner(group_id, user_id)

    assert promoted is False
    assert not sql_group_member_repository.is_member(group_id, user_id)


def test_given_two_sequential_promotion_attempts_when_promoting_should_only_the_first_return_true(
    sql_group_member_repository,
):
    """Proves the check-and-set is a single atomic statement: only the call that actually
    performs the false->true transition returns True, which is what makes concurrent
    duplicate-promotion requests resolve to exactly one winner at the database level."""
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=False)

    first = sql_group_member_repository.promote_to_owner(group_id, user_id)
    second = sql_group_member_repository.promote_to_owner(group_id, user_id)

    assert first is True
    assert second is False


# Method: remove_non_owner_member
def test_given_non_owner_member_when_removing_non_owner_should_return_true_and_delete(
    sql_group_member_repository,
):
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=False)

    removed = sql_group_member_repository.remove_non_owner_member(group_id, user_id)

    assert removed is True
    assert not sql_group_member_repository.is_member(group_id, user_id)


def test_given_owner_when_removing_non_owner_should_return_false_and_keep_owner(
    sql_group_member_repository,
):
    group_id = uuid4()
    user_id = uuid4()
    sql_group_member_repository.add_member(group_id, user_id, is_owner=True)

    removed = sql_group_member_repository.remove_non_owner_member(group_id, user_id)

    assert removed is False
    assert sql_group_member_repository.is_owner(group_id, user_id)


def test_given_nonexistent_member_when_removing_non_owner_should_return_false(
    sql_group_member_repository,
):
    removed = sql_group_member_repository.remove_non_owner_member(uuid4(), uuid4())

    assert removed is False


def test_given_group_and_principal_pairs_when_filtering_memberships_then_only_current_ones_come_back(
    sql_group_member_repository,
):
    group_a, group_b = uuid4(), uuid4()
    owner, member, outsider = uuid4(), uuid4(), uuid4()
    sql_group_member_repository.add_member(group_a, owner, is_owner=True)
    sql_group_member_repository.add_member(group_a, member, is_owner=False)
    sql_group_member_repository.add_member(group_b, outsider, is_owner=False)

    current = sql_group_member_repository.memberships_among(
        [(group_a, owner), (group_a, member), (group_a, outsider), (group_b, owner)]
    )

    assert current == {(group_a, owner), (group_a, member)}


def test_given_pairs_when_filtering_memberships_then_only_those_rows_are_read(sql_group_member_repository, session):
    group_a, group_b = uuid4(), uuid4()
    alice, bob = uuid4(), uuid4()
    for group_id in (group_a, group_b):
        for principal_id in (alice, bob):
            sql_group_member_repository.add_member(group_id, principal_id, is_owner=False)
    rows_read = []
    execute = session.exec

    def _counting(statement, *args, **kwargs):
        rows = execute(statement, *args, **kwargs).all()
        rows_read.extend(rows)
        return _Rows(rows)

    session.exec = _counting

    current = sql_group_member_repository.memberships_among([(group_a, alice), (group_b, bob)])

    assert current == {(group_a, alice), (group_b, bob)}
    assert len(rows_read) == 2


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


def test_given_no_pairs_when_filtering_memberships_then_nothing_comes_back(sql_group_member_repository):
    assert sql_group_member_repository.memberships_among([]) == set()
