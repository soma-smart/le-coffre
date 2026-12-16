"""A service account token stops working once left unused for too long, and rotating gives a working one."""

import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from main import app

BASE = "/api/iam/service-accounts"


def _reads(client, token) -> int:
    # A working token reads nothing of a missing password (404); a refused one gets a 401.
    return client.get(f"/api/passwords/{uuid4()}", headers={"Authorization": f"Bearer {token}"}).status_code


def _last_used_long_ago(database_path, account_id):
    long_ago = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=181)
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE iam__credential__token SET last_used_at = ? WHERE credential_id IN "
            "(SELECT id FROM iam__credential WHERE principal_id = ?)",
            (long_ago.isoformat(sep=" "), account_id.replace("-", "")),
        )


def test_a_token_left_unused_stops_working_until_rotated(
    authenticated_admin_client, admin_personal_group_id, client_factory, database_path, setup
):
    client = authenticated_admin_client
    bearer = client_factory()
    created = client.post(BASE, json={"group_id": str(admin_personal_group_id), "name": "nightly-backup"})
    assert created.status_code == 201, created.text
    account = created.json()
    assert _reads(bearer, account["token"]) == 404

    (listed,) = client.get(BASE, params={"group_id": str(admin_personal_group_id)}).json()["items"]
    assert listed["expires_if_unused_at"] is not None
    assert listed["idle_expired"] is False

    _last_used_long_ago(database_path, account["id"])

    assert _reads(bearer, account["token"]) == 401
    (listed,) = client.get(BASE, params={"group_id": str(admin_personal_group_id)}).json()["items"]
    assert listed["idle_expired"] is True

    rotated = client.post(f"{BASE}/{account['id']}/rotate")
    assert rotated.status_code == 200, rotated.text
    assert _reads(bearer, rotated.json()["token"]) == 404
    (listed,) = client.get(BASE, params={"group_id": str(admin_personal_group_id)}).json()["items"]
    assert listed["idle_expired"] is False


def test_an_invalid_inactivity_limit_stops_the_startup(database, monkeypatch):
    """Rather than fail every authenticated request once running."""
    monkeypatch.setenv("SERVICE_ACCOUNT_TOKEN_INACTIVITY_DAYS", "-1")

    with pytest.raises(ValueError, match="SERVICE_ACCOUNT_TOKEN_INACTIVITY_DAYS"):
        with TestClient(app):
            pass
