"""
End-to-end checks of login throttling behind a trusted proxy.

- the lock applies to one email from one address: the same email still signs in from another
- guesses spread over many addresses slow the email down, but not from an address that signed in
- the current password, checked on a password change, draws on the same counter and answers 429
"""

import pytest

from identity_access_management_context.adapters.secondary import InMemoryLoginLockoutGateway
from main import app

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "admin-password-123"
ADDRESS_A = {"X-Forwarded-For": "203.0.113.10"}
ADDRESS_B = {"X-Forwarded-For": "203.0.113.20"}


@pytest.fixture
def behind_trusted_proxy(authenticated_admin_client):
    """Trust the test client as the proxy and give the lock a window long enough to observe."""
    saved = (
        app.state.rate_limit_trusted_proxies,
        app.state.rate_limit_trusted_proxy_hops,
        app.state.login_lockout_gateway,
    )
    app.state.rate_limit_trusted_proxies = {"testclient"}
    app.state.rate_limit_trusted_proxy_hops = 1
    app.state.login_lockout_gateway = InMemoryLoginLockoutGateway(max_failures=5, lockout_seconds=60)
    yield authenticated_admin_client
    (
        app.state.rate_limit_trusted_proxies,
        app.state.rate_limit_trusted_proxy_hops,
        app.state.login_lockout_gateway,
    ) = saved


def test_a_lock_on_one_address_leaves_the_account_open_from_another(behind_trusted_proxy, client_factory):
    attacker = client_factory()
    attacker.disable_auto_csrf()
    wrong = {"email": ADMIN_EMAIL, "password": "not-the-password"}

    for _ in range(5):
        response = attacker.post("/api/auth/login", json=wrong, headers=ADDRESS_A)
        assert response.status_code == 401
        assert "Retry-After" not in response.headers
    locked = attacker.post("/api/auth/login", json=wrong, headers=ADDRESS_A)
    assert locked.status_code == 401
    assert int(locked.headers["Retry-After"]) > 0

    owner = client_factory()
    owner.disable_auto_csrf()
    response = owner.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, headers=ADDRESS_B)
    assert response.status_code == 200
    print("✓ The lock on one address does not keep the owner out from another")


def test_guessing_the_current_password_is_limited_like_a_login(behind_trusted_proxy):
    client = behind_trusted_proxy

    for _ in range(5):
        response = client.put(
            "/api/users/me/password",
            json={"old_password": "not-the-password", "new_password": "AnotherPassword456!"},
            headers=ADDRESS_A,
        )
        assert response.status_code == 400
    refused = client.put(
        "/api/users/me/password",
        json={"old_password": ADMIN_PASSWORD, "new_password": "AnotherPassword456!"},
        headers=ADDRESS_A,
    )

    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) > 0
    # Refused before any check: the password did not change.
    login = client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}, headers=ADDRESS_B)
    assert login.status_code == 200
    print("✓ Wrong current passwords hit the same limit, with 429 and Retry-After")


def test_guesses_spread_over_addresses_do_not_keep_the_owner_out_of_a_known_address(
    behind_trusted_proxy, client_factory
):
    owner = client_factory()
    owner.disable_auto_csrf()
    right = {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    assert owner.post("/api/auth/login", json=right, headers=ADDRESS_A).status_code == 200

    attacker = client_factory()
    attacker.disable_auto_csrf()
    wrong = {"email": ADMIN_EMAIL, "password": "not-the-password"}
    for index in range(20):
        response = attacker.post("/api/auth/login", json=wrong, headers={"X-Forwarded-For": f"198.51.100.{index}"})
        assert response.status_code == 401
    slowed = attacker.post("/api/auth/login", json=wrong, headers={"X-Forwarded-For": "198.51.100.99"})
    assert int(slowed.headers["Retry-After"]) > 0

    assert owner.post("/api/auth/login", json=right, headers=ADDRESS_A).status_code == 200
    print("✓ The slowdown spares the address the owner signed in from")
