"""One email, one person, whatever its case."""

PASSWORD = "SecurePassword123!"


def _create_user(admin_client, email: str, name: str = "Bob Durand"):
    return admin_client.post(
        "/api/users",
        json={"username": name.split()[0].lower(), "email": email, "name": name, "password": PASSWORD},
    )


def _login(client, email: str) -> int:
    return client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code


def test_an_email_taken_in_another_case_is_refused_and_the_owner_logs_in_with_any_case(
    authenticated_admin_client, client_factory, setup
):
    admin_client = authenticated_admin_client
    assert _create_user(admin_client, "Bob@Example.com").status_code in (200, 201)

    assert _create_user(admin_client, "BOB@EXAMPLE.COM", name="Bob Impostor").status_code == 409

    other = _create_user(admin_client, "carol@example.com", name="Carol Martin")
    renamed = admin_client.put(
        f"/api/users/{other.json()['id']}",
        json={"username": "carol", "email": " bob@example.COM", "name": "Bob Durand"},
    )
    assert renamed.status_code == 409, renamed.text

    assert _login(client_factory(), "bOB@example.com ") == 200


def test_searching_users_tells_namesakes_apart_by_their_email(authenticated_admin_client, setup):
    admin_client = authenticated_admin_client
    _create_user(admin_client, "bob.durand@example.com")
    _create_user(admin_client, "bob.durand@partner.example", name="Bob Durand")

    found = admin_client.get("/api/users/search", params={"q": "Bob Durand"})

    assert found.status_code == 200, found.text
    assert sorted(user["email"] for user in found.json()) == ["bob.durand@example.com", "bob.durand@partner.example"]
