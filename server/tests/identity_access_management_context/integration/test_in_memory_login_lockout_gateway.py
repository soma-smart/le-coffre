import threading
from datetime import UTC, datetime, timedelta

import pytest

from identity_access_management_context.adapters.secondary.in_memory_login_lockout_gateway import (
    InMemoryLoginLockoutGateway,
)
from identity_access_management_context.application.gateways import LoginAttemptDecision

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
ALICE = "alice@lecoffre.com"
BOB = "bob@lecoffre.com"
IP_A = "203.0.113.10"
IP_B = "203.0.113.20"


@pytest.fixture
def gateway() -> InMemoryLoginLockoutGateway:
    return InMemoryLoginLockoutGateway(max_failures=3, lockout_seconds=60, email_slowdown_threshold=6)


def _fail(gateway: InMemoryLoginLockoutGateway, times: int, ip: str = IP_A, at: datetime = T0) -> None:
    for _ in range(times):
        assert not gateway.register_attempt([ALICE], ip, at).refused


def _succeed(gateway: InMemoryLoginLockoutGateway, ip: str, at: datetime = T0) -> None:
    decision = gateway.register_attempt([ALICE], ip, at)
    assert not decision.refused
    gateway.record_successful_login(decision.attempt_id)


# ── Lock per email and address ─────────────────────────────────────────


def test_attempts_below_the_threshold_are_allowed(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 2)

    decision = gateway.register_attempt([ALICE], IP_A, T0)

    assert not decision.refused
    assert decision.attempt_id is not None


def test_the_attempt_after_the_threshold_is_locked_out(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 3)

    decision = gateway.register_attempt([ALICE], IP_A, T0 + timedelta(seconds=45))

    assert decision == LoginAttemptDecision(retry_after_seconds=15)


def test_a_lockout_on_one_address_leaves_the_same_email_open_from_another(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 3, ip=IP_A)

    assert not gateway.register_attempt([ALICE], IP_B, T0).refused


def test_a_lockout_on_one_email_leaves_another_email_open_from_the_same_address(
    gateway: InMemoryLoginLockoutGateway,
):
    _fail(gateway, 3)

    assert not gateway.register_attempt(["bob@lecoffre.com"], IP_A, T0).refused


def test_the_email_is_compared_without_case_or_surrounding_spaces(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 3)

    assert gateway.register_attempt(["  ALICE@LeCoffre.com "], IP_A, T0).refused


def test_refused_attempts_do_not_extend_the_lockout(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 3)
    for offset in (10, 11, 12):
        gateway.register_attempt([ALICE], IP_A, T0 + timedelta(seconds=offset))

    assert gateway.register_attempt([ALICE], IP_A, T0 + timedelta(seconds=12)).retry_after_seconds == 48
    assert not gateway.register_attempt([ALICE], IP_A, T0 + timedelta(seconds=61)).refused


def test_an_expired_lockout_starts_a_fresh_count(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 3)
    later = T0 + timedelta(seconds=61)

    _fail(gateway, 2, at=later)

    assert not gateway.register_attempt([ALICE], IP_A, later).refused


def test_a_successful_login_clears_the_count_of_its_address(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 2)

    _succeed(gateway, IP_A)
    _fail(gateway, 2)

    assert not gateway.register_attempt([ALICE], IP_A, T0).refused


def test_a_count_left_idle_for_an_hour_is_forgotten(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 2)

    _fail(gateway, 2, at=T0 + timedelta(hours=1))

    assert not gateway.register_attempt([ALICE], IP_A, T0 + timedelta(hours=1)).refused


def test_concurrent_attempts_never_get_past_the_threshold():
    """Counting happens on entry, under the lock: parallel requests cannot all
    pass the check before the first failure is recorded."""
    gateway = InMemoryLoginLockoutGateway(max_failures=5, lockout_seconds=60, email_slowdown_threshold=0)
    barrier = threading.Barrier(20)
    allowed: list[bool] = []

    def attempt() -> None:
        barrier.wait()
        allowed.append(not gateway.register_attempt([ALICE], IP_A, T0).refused)

    threads = [threading.Thread(target=attempt) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert allowed.count(True) == 5


# ── Slowdown per email, across addresses ───────────────────────────────


def _spread_failures(gateway: InMemoryLoginLockoutGateway, count: int, at: datetime = T0) -> list[LoginAttemptDecision]:
    """One attempt per address, so the per-address lock never kicks in."""
    return [gateway.register_attempt([ALICE], f"198.51.100.{index}", at) for index in range(count)]


def test_failures_spread_over_addresses_slow_the_email_down_past_the_threshold(
    gateway: InMemoryLoginLockoutGateway,
):
    decisions = _spread_failures(gateway, 6)

    assert not any(decision.refused for decision in decisions)
    slowed = gateway.register_attempt([ALICE], IP_B, T0)
    assert slowed == LoginAttemptDecision(retry_after_seconds=1, slowed_down=True)
    assert not gateway.register_attempt([ALICE], IP_B, T0 + timedelta(seconds=1)).refused


def test_the_wait_doubles_with_each_further_failure_up_to_the_lockout_duration(
    gateway: InMemoryLoginLockoutGateway,
):
    _spread_failures(gateway, 6)
    now = T0
    waits = []
    for index in range(10):
        now += timedelta(seconds=waits[-1] if waits else 1)
        assert not gateway.register_attempt([ALICE], f"192.0.2.{index}", now).refused
        waits.append(gateway.register_attempt([ALICE], IP_B, now).retry_after_seconds)

    assert waits == [2, 4, 8, 16, 32, 60, 60, 60, 60, 60]


def test_the_attempt_that_crosses_the_threshold_is_flagged_once(gateway: InMemoryLoginLockoutGateway):
    decisions = _spread_failures(gateway, 6)
    later = T0 + timedelta(seconds=1)
    next_decision = gateway.register_attempt([ALICE], IP_B, later)

    assert [decision.slowdown_started_for for decision in decisions] == [()] * 5 + [(ALICE,)]
    assert not next_decision.refused
    assert next_decision.slowdown_started_for == ()


def test_an_hour_without_attempts_ends_the_slowdown_and_rearms_the_flag(gateway: InMemoryLoginLockoutGateway):
    _spread_failures(gateway, 6)
    an_hour_later = T0 + timedelta(hours=1)

    decisions = _spread_failures(gateway, 6, at=an_hour_later)

    assert not any(decision.refused for decision in decisions)
    assert decisions[-1].slowdown_started_for == (ALICE,)


def test_a_successful_login_does_not_count_towards_the_slowdown(gateway: InMemoryLoginLockoutGateway):
    for index in range(10):
        ip = f"198.51.100.{index}"
        _succeed(gateway, ip)

    assert not gateway.register_attempt([ALICE], IP_A, T0).refused


def test_the_email_whose_slowdown_starts_is_given_normalized(gateway: InMemoryLoginLockoutGateway):
    _spread_failures(gateway, 5)

    decision = gateway.register_attempt([" Alice@LeCoffre.com "], IP_B, T0)

    assert decision.slowdown_started_for == (ALICE,)


def test_a_right_password_on_the_attempt_that_starts_the_slowdown_takes_it_back(
    gateway: InMemoryLoginLockoutGateway,
):
    _spread_failures(gateway, 5)
    right = gateway.register_attempt([ALICE], IP_B, T0)
    assert right.slowdown_started_for == (ALICE,)

    gateway.record_successful_login(right.attempt_id)

    assert gateway.register_attempt([ALICE], IP_A, T0).slowdown_started_for == (ALICE,)


def test_a_right_password_only_takes_back_a_slowdown_its_own_attempt_started(
    gateway: InMemoryLoginLockoutGateway,
):
    _spread_failures(gateway, 4)
    holder = gateway.register_attempt([ALICE], IP_B, T0)
    guess = gateway.register_attempt([ALICE], "192.0.2.1", T0)
    assert guess.slowdown_started_for == (ALICE,)

    gateway.record_successful_login(holder.attempt_id)

    # The guess goes on to fail and its holder is told: the next guess must not tell them again.
    assert gateway.register_attempt([ALICE], "192.0.2.2", T0).slowdown_started_for == ()


def test_a_right_password_while_slowed_down_restores_the_wait_of_the_last_failure(
    gateway: InMemoryLoginLockoutGateway,
):
    _spread_failures(gateway, 6)
    later = T0 + timedelta(seconds=1)
    right = gateway.register_attempt([ALICE], IP_B, later)
    assert not right.refused

    gateway.record_successful_login(right.attempt_id)

    assert not gateway.register_attempt([ALICE], IP_A, later).refused


# ── Addresses known to have signed in ──────────────────────────────────


def test_an_address_that_signed_in_is_spared_the_slowdown(gateway: InMemoryLoginLockoutGateway):
    _succeed(gateway, IP_A)
    _spread_failures(gateway, 10)

    assert gateway.register_attempt([ALICE], IP_B, T0).refused
    assert not gateway.register_attempt([ALICE], IP_A, T0).refused


def test_a_known_address_keeps_its_own_lock(gateway: InMemoryLoginLockoutGateway):
    _succeed(gateway, IP_A)

    _fail(gateway, 3)

    assert gateway.register_attempt([ALICE], IP_A, T0).refused


def test_failures_from_a_known_address_do_not_feed_the_slowdown(gateway: InMemoryLoginLockoutGateway):
    _succeed(gateway, IP_A)
    for minute in range(3):
        _fail(gateway, 2, at=T0 + timedelta(minutes=minute))
        _succeed(gateway, IP_A, at=T0 + timedelta(minutes=minute))

    _spread_failures(gateway, 5)

    assert not gateway.register_attempt([ALICE], IP_B, T0).refused


def test_an_address_is_known_for_thirty_days_after_signing_in(gateway: InMemoryLoginLockoutGateway):
    _succeed(gateway, IP_A)
    a_month_later = T0 + timedelta(days=30)

    _spread_failures(gateway, 6, at=a_month_later)

    assert gateway.register_attempt([ALICE], IP_A, a_month_later).refused


def test_an_attempt_reported_too_late_is_a_failure(gateway: InMemoryLoginLockoutGateway):
    late = gateway.register_attempt([ALICE], IP_A, T0)
    six_minutes_later = T0 + timedelta(minutes=6)
    gateway.register_attempt([BOB], IP_B, six_minutes_later)

    gateway.record_successful_login(late.attempt_id)

    _spread_failures(gateway, 6, at=six_minutes_later)
    assert gateway.register_attempt([ALICE], IP_A, six_minutes_later).refused


def test_a_threshold_of_zero_disables_the_slowdown():
    gateway = InMemoryLoginLockoutGateway(max_failures=3, lockout_seconds=60, email_slowdown_threshold=0)

    decisions = _spread_failures(gateway, 50)

    assert not any(decision.refused or decision.slowdown_started_for for decision in decisions)


# ── One attempt covering several emails ───────────────────────────────


def test_an_attempt_covering_several_emails_counts_for_each(gateway: InMemoryLoginLockoutGateway):
    for _ in range(3):
        assert not gateway.register_attempt([ALICE, BOB], IP_A, T0).refused

    assert gateway.register_attempt([ALICE], IP_A, T0).refused
    assert gateway.register_attempt([BOB], IP_A, T0).refused


def test_an_attempt_refused_by_one_email_is_counted_for_none(gateway: InMemoryLoginLockoutGateway):
    _fail(gateway, 3)

    for _ in range(5):
        refused = gateway.register_attempt([ALICE, BOB], IP_A, T0 + timedelta(seconds=10))
        assert refused == LoginAttemptDecision(retry_after_seconds=50)

    assert not gateway.register_attempt([BOB], IP_A, T0).refused


# ── Memory ─────────────────────────────────────────────────────────────


def test_idle_entries_are_dropped_once_the_table_grows_past_its_bound():
    gateway = InMemoryLoginLockoutGateway(
        max_failures=3, lockout_seconds=60, email_slowdown_threshold=6, max_entries=10
    )
    for index in range(10):
        gateway.register_attempt([f"user{index}@lecoffre.com"], IP_A, T0)

    gateway.register_attempt([ALICE], IP_A, T0 + timedelta(hours=2))

    assert gateway.tracked_entry_count() == 2


def test_live_entries_survive_the_sweep():
    gateway = InMemoryLoginLockoutGateway(max_failures=3, lockout_seconds=60, email_slowdown_threshold=6, max_entries=4)
    _fail(gateway, 3)

    for index in range(4):
        gateway.register_attempt([f"user{index}@lecoffre.com"], IP_A, T0 + timedelta(seconds=1))

    assert gateway.register_attempt([ALICE], IP_A, T0 + timedelta(seconds=2)).refused


# ── Configuration ──────────────────────────────────────────────────────


def test_given_max_failures_is_zero_when_instantiating_should_raise_value_error():
    with pytest.raises(ValueError, match="max_failures"):
        InMemoryLoginLockoutGateway(max_failures=0, lockout_seconds=60)


def test_given_lockout_seconds_is_zero_when_instantiating_should_raise_value_error():
    with pytest.raises(ValueError, match="lockout_seconds"):
        InMemoryLoginLockoutGateway(max_failures=3, lockout_seconds=0)


def test_given_a_negative_slowdown_threshold_when_instantiating_should_raise_value_error():
    with pytest.raises(ValueError, match="email_slowdown_threshold"):
        InMemoryLoginLockoutGateway(max_failures=3, lockout_seconds=60, email_slowdown_threshold=-1)


@pytest.mark.parametrize("retry_after", [0, -1, -60])
def test_a_refusal_always_carries_a_positive_wait(retry_after: int):
    with pytest.raises(ValueError, match="retry_after_seconds"):
        LoginAttemptDecision(retry_after_seconds=retry_after)
