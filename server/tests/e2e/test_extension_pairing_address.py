"""A pairing approved from another address than the one that started it.

The approval page tells it, approving then needs a confirmation, and the token
it mints lasts a day instead of the configured lifetime.
"""

import base64
import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from main import app

STARTED_FROM = {"X-Forwarded-For": "203.0.113.10"}
ELSEWHERE = {"X-Forwarded-For": "198.51.100.20"}
VERIFIER = "e2e-pairing-address-verifier-that-is-long-enough-to-pass"


@pytest.fixture
def behind_trusted_proxy(authenticated_admin_client):
    """Trust the test client as the proxy, so each request can name its client address."""
    saved = (app.state.rate_limit_trusted_proxies, app.state.rate_limit_trusted_proxy_hops)
    app.state.rate_limit_trusted_proxies = {"testclient"}
    app.state.rate_limit_trusted_proxy_hops = 1
    yield authenticated_admin_client
    app.state.rate_limit_trusted_proxies, app.state.rate_limit_trusted_proxy_hops = saved


def _register(device, headers=STARTED_FROM) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
    registered = device.post(
        "/api/extension/device",
        json={"code_challenge": challenge, "code_challenge_method": "S256", "device_name": "Chrome on macOS"},
        headers=headers,
    )
    assert registered.status_code == 201, registered.text
    return registered.json()["user_code"]


def _exchange(device, user_code: str) -> dict:
    exchanged = device.post(
        "/api/extension/device/exchange",
        json={"user_code": user_code, "code_verifier": VERIFIER},
        headers=STARTED_FROM,
    )
    assert exchanged.status_code == 200, exchanged.text
    return exchanged.json()


def _lifetime(token: dict) -> timedelta:
    return datetime.fromisoformat(token["expires_at"]).replace(tzinfo=UTC) - datetime.now(UTC)


def test_a_pairing_from_another_address_is_not_approved_without_a_confirmation(behind_trusted_proxy, client_factory):
    approver, device = behind_trusted_proxy, client_factory()
    user_code = _register(device)

    details = approver.get(f"/api/extension/pairing/{user_code}", headers=ELSEWHERE).json()
    refused = approver.post(f"/api/extension/pairing/{user_code}/approve", headers=ELSEWHERE)

    assert details["from_viewer_address"] is False
    assert details["access_lifetime_seconds"] == 86400
    assert refused.status_code == 428, refused.text
    assert _exchange(device, user_code)["status"] == "pending"


def test_a_confirmed_pairing_from_another_address_mints_a_token_for_a_day(behind_trusted_proxy, client_factory):
    approver, device = behind_trusted_proxy, client_factory()
    user_code = _register(device)

    approved = approver.post(
        f"/api/extension/pairing/{user_code}/approve", json={"confirm_other_address": True}, headers=ELSEWHERE
    )

    assert approved.status_code == 204, approved.text
    token = _exchange(device, user_code)
    assert token["status"] == "approved"
    assert timedelta(hours=23) < _lifetime(token) <= timedelta(hours=24)


def test_a_pairing_from_the_approver_s_address_keeps_the_configured_lifetime(behind_trusted_proxy, client_factory):
    approver, device = behind_trusted_proxy, client_factory()
    user_code = _register(device)

    details = approver.get(f"/api/extension/pairing/{user_code}", headers=STARTED_FROM).json()
    approved = approver.post(f"/api/extension/pairing/{user_code}/approve", headers=STARTED_FROM)

    assert details["from_viewer_address"] is True
    assert approved.status_code == 204, approved.text
    assert _lifetime(_exchange(device, user_code)) > timedelta(days=29)


def test_a_confirmed_pairing_mints_a_token_for_a_day_even_from_the_request_s_address(
    behind_trusted_proxy, client_factory
):
    approver, device = behind_trusted_proxy, client_factory()
    user_code = _register(device)

    approved = approver.post(
        f"/api/extension/pairing/{user_code}/approve", json={"confirm_other_address": True}, headers=STARTED_FROM
    )

    assert approved.status_code == 204, approved.text
    assert _lifetime(_exchange(device, user_code)) <= timedelta(hours=24)


def test_a_proxy_that_forwards_no_client_address_never_counts_as_the_same_address(behind_trusted_proxy, client_factory):
    """Every request through it would carry the proxy's own address."""
    approver, device = behind_trusted_proxy, client_factory()
    user_code = _register(device, headers={})

    details = approver.get(f"/api/extension/pairing/{user_code}").json()
    refused = approver.post(f"/api/extension/pairing/{user_code}/approve")

    assert details["created_from_ip"] is None
    assert details["from_viewer_address"] is False
    assert refused.status_code == 428, refused.text
