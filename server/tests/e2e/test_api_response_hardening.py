"""What the API discloses: to whom, in which error, and for how long it may be kept."""

from fastapi.testclient import TestClient

from main import app
from shared_kernel.adapters.primary.dependencies import get_current_user
from vault_management_context.adapters.primary.fastapi.app_dependencies import get_vault_status_usecase

USER_PASSWORD = "SecurePassword123!"


def _create_user(admin_client, username: str) -> str:
    response = admin_client.post(
        "/api/users/",
        json={"username": username, "email": f"{username}@example.com", "name": username, "password": USER_PASSWORD},
    )
    assert response.status_code in (200, 201), response.text
    return response.json()["id"]


def _login(client_factory, username: str):
    client = client_factory()
    response = client.post("/api/auth/login", json={"email": f"{username}@example.com", "password": USER_PASSWORD})
    assert response.status_code == 200, response.text
    return client


def _create_group(client, name: str) -> str:
    response = client.post("/api/groups/", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_a_user_lookup_does_not_tell_roles(authenticated_admin_client, client_factory, setup):
    admin_id = authenticated_admin_client.get("/api/users/me").json()["id"]
    _create_user(authenticated_admin_client, "curious")
    curious = _login(client_factory, "curious")

    found = curious.get(f"/api/users/{admin_id}")

    assert found.status_code == 200, found.text
    assert "roles" not in found.json()


def test_a_recipient_of_a_share_sees_only_what_concerns_its_own_group(
    authenticated_admin_client, client_factory, setup
):
    admin = authenticated_admin_client
    for username in ("keeper", "reader", "outsider"):
        _create_user(admin, username)
    keeper, reader, outsider = (_login(client_factory, name) for name in ("keeper", "reader", "outsider"))
    infra = _create_group(keeper, "Infra")
    readers = _create_group(reader, "Readers")
    others = _create_group(outsider, "Others")
    created = keeper.post(
        "/api/passwords", json={"name": "Wiki", "password": "s3cret-value", "folder": "Work", "group_id": infra}
    )
    assert created.status_code == 201, created.text
    password_id = created.json()["id"]
    for group_id in (readers, others):
        shared = keeper.post(f"/api/passwords/{password_id}/share", json={"group_id": group_id})
        assert shared.status_code == 201, shared.text
    assert keeper.get(f"/api/passwords/{password_id}").status_code == 200

    access = reader.get(f"/api/passwords/{password_id}/access")
    events = reader.get(f"/api/passwords/{password_id}/events")

    assert access.status_code == 200, access.text
    assert {group["group_id"] for group in access.json()["group_access_list"]} == {infra, readers}
    assert events.status_code == 200, events.text
    seen = [(event["event_type"], event["event_data"].get("shared_with_group_id")) for event in events.json()["events"]]
    assert seen == [("PasswordSharedEvent", readers)]
    whole = keeper.get(f"/api/passwords/{password_id}/events").json()["events"]
    assert {event["event_type"] for event in whole} >= {"PasswordAccessedEvent", "PasswordSharedEvent"}


def test_a_secret_is_not_kept_in_any_cache(authenticated_admin_client, admin_personal_group_id, setup):
    created = authenticated_admin_client.post(
        "/api/passwords",
        json={"name": "Bank", "password": "s3cret-value", "folder": "Work", "group_id": admin_personal_group_id},
    )
    assert created.status_code == 201, created.text

    read = authenticated_admin_client.get(f"/api/passwords/{created.json()['id']}")

    assert read.status_code == 200, read.text
    assert read.headers["Cache-Control"] == "no-store"


def test_a_non_admin_is_refused_with_403_on_admin_only_writes(authenticated_admin_client, client_factory, setup):
    _create_user(authenticated_admin_client, "plain")
    plain = _login(client_factory, "plain")

    sso = plain.post(
        "/api/auth/sso/configure",
        json={
            "client_id": "vault",
            "client_secret": "secret",
            "discovery_url": "https://sso.example.com/.well-known/openid-configuration",
        },
    )
    user = plain.post(
        "/api/users/",
        json={"username": "extra", "email": "extra@example.com", "name": "Extra", "password": USER_PASSWORD},
    )

    assert sso.status_code == 403, sso.text
    assert user.status_code == 403, user.text


class _FailingStatus:
    def execute(self, command):
        raise RuntimeError("could not connect to server: host postgres")


def test_a_vault_status_failure_does_not_tell_its_cause(unauthenticated_client):
    app.dependency_overrides[get_vault_status_usecase] = _FailingStatus
    try:
        response = unauthenticated_client.get("/api/vault/status")
    finally:
        app.dependency_overrides.pop(get_vault_status_usecase)

    assert response.status_code == 500
    assert "postgres" not in response.text


def test_a_request_refused_before_reaching_a_route_carries_the_same_headers(authenticated_admin_client):
    authenticated_admin_client.disable_auto_csrf()
    try:
        refused = authenticated_admin_client.post("/api/groups/", json={"name": "No token"})
    finally:
        authenticated_admin_client.enable_auto_csrf()

    assert refused.status_code == 403, refused.text
    assert refused.headers["Cache-Control"] == "no-store"
    assert refused.headers["X-Frame-Options"] == "DENY"


def test_a_request_during_startup_carries_the_same_headers(unauthenticated_client):
    app.state.ready = False
    try:
        starting = unauthenticated_client.get("/api/vault/status")
    finally:
        app.state.ready = True

    assert starting.status_code == 503
    assert starting.headers["Cache-Control"] == "no-store"


def test_an_unhandled_error_carries_the_same_headers(database, env_vars):
    def failing_user():
        raise RuntimeError("boom")

    app.dependency_overrides[get_current_user] = failing_user
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            app.state.ready = True
            failed = client.get("/api/users/me")
    finally:
        app.dependency_overrides.pop(get_current_user)

    assert failed.status_code == 500
    assert failed.headers["Cache-Control"] == "no-store"
