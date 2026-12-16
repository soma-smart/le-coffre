"""Deleting the only owner of a group still in use is refused until the group has another owner."""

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


def test_given_the_only_owner_of_a_group_holding_passwords_when_deleted_then_it_waits_for_another_owner(
    authenticated_admin_client, client_factory, setup
):
    admin = authenticated_admin_client
    leaver_id = _create_user(admin, "leaver")
    leaver = _login(client_factory, "leaver")
    finance_id = _create_group(leaver, "Finance")
    empty_id = _create_group(leaver, "Empty")
    created = leaver.post(
        "/api/passwords",
        json={"name": "Bank", "password": "s3cret-value", "folder": "Work", "group_id": finance_id},
    )
    assert created.status_code == 201, created.text

    refused = admin.delete(f"/api/users/{leaver_id}")

    assert refused.status_code == 409, refused.text
    assert "Finance" in refused.json()["detail"]
    assert "Empty" not in refused.json()["detail"]
    _login(client_factory, "leaver")

    # The way out: the admin makes another member of the group an owner.
    successor_id = _create_user(admin, "successor")
    assert leaver.post(f"/api/groups/{finance_id}/members", json={"user_id": successor_id}).status_code == 201
    assert admin.post(f"/api/groups/{finance_id}/owners", json={"user_id": successor_id}).status_code == 201

    assert admin.delete(f"/api/users/{leaver_id}").status_code == 204

    finance = admin.get(f"/api/groups/{finance_id}")
    assert finance.status_code == 200, finance.text
    assert finance.json()["owners"] == [successor_id]
    assert admin.get(f"/api/groups/{empty_id}").status_code == 404


def test_given_a_personal_password_shared_with_a_team_when_its_owner_is_deleted_then_the_team_loses_it(
    authenticated_admin_client, client_factory, setup
):
    admin = authenticated_admin_client
    leaver_id = _create_user(admin, "leaver")
    reader_id = _create_user(admin, "reader")
    leaver = _login(client_factory, "leaver")
    reader = _login(client_factory, "reader")
    personal_group_id = leaver.get("/api/users/me").json()["personal_group_id"]
    created = leaver.post(
        "/api/passwords",
        json={"name": "Wiki", "password": "s3cret-value", "folder": "Work", "group_id": personal_group_id},
    )
    assert created.status_code == 201, created.text
    password_id = created.json()["id"]
    team_id = _create_group(leaver, "Team")
    assert leaver.post(f"/api/groups/{team_id}/members", json={"user_id": reader_id}).status_code == 201
    assert leaver.post(f"/api/groups/{team_id}/owners", json={"user_id": reader_id}).status_code == 201
    shared = leaver.post(f"/api/passwords/{password_id}/share", json={"group_id": team_id})
    assert shared.status_code in (200, 201), shared.text
    assert reader.get(f"/api/passwords/{password_id}").status_code == 200

    assert admin.delete(f"/api/users/{leaver_id}").status_code == 204

    assert reader.get(f"/api/passwords/{password_id}").status_code == 404
