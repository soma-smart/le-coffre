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


def _leaver_alone_in_a_used_group(admin, client_factory) -> tuple[str, object, str, str]:
    leaver_id = _create_user(admin, "leaver")
    leaver = _login(client_factory, "leaver")
    finance_id = _create_group(leaver, "Finance")
    created = leaver.post(
        "/api/passwords",
        json={"name": "Bank", "password": "s3cret-value", "folder": "Work", "group_id": finance_id},
    )
    assert created.status_code == 201, created.text
    return leaver_id, leaver, finance_id, created.json()["id"]


def _delete(admin, user_id: str, groups: list[dict]):
    # TestClient.delete takes no body.
    return admin._request_with_csrf(admin.request, "DELETE", f"/api/users/{user_id}", json={"groups": groups})


def test_given_the_only_member_of_a_used_group_when_previewing_their_deletion_then_the_group_is_listed(
    authenticated_admin_client, client_factory, setup
):
    admin = authenticated_admin_client
    leaver_id, leaver, finance_id, _ = _leaver_alone_in_a_used_group(admin, client_factory)
    personal_group_id = leaver.get("/api/users/me").json()["personal_group_id"]
    leaver.post(
        "/api/passwords",
        json={"name": "Wiki", "password": "s3cret-value", "folder": "Work", "group_id": personal_group_id},
    )

    preview = admin.get(f"/api/users/{leaver_id}/deletion-preview")

    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "personal_password_count": 1,
        "groups": [{"id": finance_id, "name": "Finance", "owned_password_count": 1, "shared_password_count": 0}],
    }
    assert leaver.get(f"/api/users/{leaver_id}/deletion-preview").status_code == 403


def test_given_the_only_member_of_a_used_group_when_deleted_with_a_hand_over_then_the_new_owner_keeps_its_passwords(
    authenticated_admin_client, client_factory, setup
):
    admin = authenticated_admin_client
    leaver_id, _, finance_id, password_id = _leaver_alone_in_a_used_group(admin, client_factory)
    successor_id = _create_user(admin, "successor")
    successor = _login(client_factory, "successor")
    admin_id = admin.get("/api/users/me").json()["id"]

    to_self = _delete(admin, leaver_id, [{"group_id": finance_id, "action": "hand_over", "new_owner_id": admin_id}])
    assert to_self.status_code == 400, to_self.text
    # A decision the groups no longer call for, as on a retry once it was applied: the client refreshes.
    stale = _delete(
        admin,
        leaver_id,
        [
            {"group_id": finance_id, "action": "hand_over", "new_owner_id": successor_id},
            {"group_id": _create_group(admin, "Unrelated"), "action": "delete"},
        ],
    )
    assert stale.status_code == 409, stale.text

    deleted = _delete(admin, leaver_id, [{"group_id": finance_id, "action": "hand_over", "new_owner_id": successor_id}])

    assert deleted.status_code == 204, deleted.text
    assert admin.get(f"/api/groups/{finance_id}").json()["owners"] == [successor_id]
    assert successor.get(f"/api/passwords/{password_id}").status_code == 200


def test_given_the_only_member_of_a_used_group_when_deleted_with_the_group_then_its_passwords_go_everywhere(
    authenticated_admin_client, client_factory, setup
):
    admin = authenticated_admin_client
    leaver_id, leaver, finance_id, password_id = _leaver_alone_in_a_used_group(admin, client_factory)
    _create_user(admin, "reader")
    reader = _login(client_factory, "reader")
    team_id = _create_group(reader, "Team")
    assert reader.post(f"/api/groups/{team_id}/members", json={"user_id": leaver_id}).status_code == 201
    shared = leaver.post(f"/api/passwords/{password_id}/share", json={"group_id": team_id})
    assert shared.status_code in (200, 201), shared.text
    assert reader.get(f"/api/passwords/{password_id}").status_code == 200

    deleted = _delete(admin, leaver_id, [{"group_id": finance_id, "action": "delete"}])

    assert deleted.status_code == 204, deleted.text
    assert admin.get(f"/api/groups/{finance_id}").status_code == 404
    assert reader.get(f"/api/passwords/{password_id}").status_code == 404
