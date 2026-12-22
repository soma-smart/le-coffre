"""A share lands in a group without its owners asking for it: they can drop it."""

from tests.e2e.conftest import get_personal_group_id

USER_PASSWORD = "AnotherStrongP@ssw0rd1"


def _signed_in_user(admin_client, client_factory, username: str) -> tuple:
    created = admin_client.post(
        "/api/users/",
        json={"username": username, "email": f"{username}@example.com", "name": username, "password": USER_PASSWORD},
    )
    assert created.status_code in (200, 201), created.text
    client = client_factory()
    login = client.post("/api/auth/login", json={"email": f"{username}@example.com", "password": USER_PASSWORD})
    assert login.status_code == 200, login.text
    if hasattr(client, "refresh_csrf_token"):
        client.refresh_csrf_token()
    return created.json()["id"], client


def _shared_password(admin_client, admin_personal_group_id: str, recipient_group_id: str) -> str:
    created = admin_client.post(
        "/api/passwords",
        json={"name": "Unsolicited", "password": "S3cret-value!", "group_id": admin_personal_group_id},
    )
    assert created.status_code == 201, created.text
    password_id = created.json()["id"]
    shared = admin_client.post(f"/api/passwords/{password_id}/share", json={"group_id": recipient_group_id})
    assert shared.status_code == 201, shared.text
    return password_id


def _listed_ids(client) -> set[str]:
    response = client.get("/api/passwords/list")
    assert response.status_code == 200, response.text
    return {password["id"] for password in response.json()}


def test_the_owner_of_a_personal_group_removes_a_share_it_received(
    authenticated_admin_client, admin_personal_group_id, client_factory, setup
):
    bob_id, bob = _signed_in_user(authenticated_admin_client, client_factory, "bob")
    bob_group_id = get_personal_group_id(bob)
    password_id = _shared_password(authenticated_admin_client, admin_personal_group_id, bob_group_id)
    assert password_id in _listed_ids(bob)

    assert bob.delete(f"/api/passwords/{password_id}/share/{bob_group_id}").status_code == 204

    assert password_id not in _listed_ids(bob)
    events = authenticated_admin_client.get(f"/api/passwords/{password_id}/events").json()["events"]
    (unshared,) = [event for event in events if event["event_type"] == "PasswordUnsharedEvent"]
    assert unshared["actor_principal_id"] == bob_id


def test_a_plain_member_of_the_receiving_group_cannot_remove_the_share(
    authenticated_admin_client, admin_personal_group_id, client_factory, setup
):
    bob_id, bob = _signed_in_user(authenticated_admin_client, client_factory, "bob")
    team_id = authenticated_admin_client.post("/api/groups/", json={"name": "Team"}).json()["id"]
    assert (
        authenticated_admin_client.post(f"/api/groups/{team_id}/members", json={"user_id": bob_id}).status_code == 201
    )
    password_id = _shared_password(authenticated_admin_client, admin_personal_group_id, team_id)

    assert bob.delete(f"/api/passwords/{password_id}/share/{team_id}").status_code == 403

    assert password_id in _listed_ids(bob)
