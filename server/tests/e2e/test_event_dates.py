"""Every date a history gives the front carries its timezone.

Dates are stored in naive UTC. Sent without their offset, the browser reads them
as local time: an hour or two off in France.
"""

from datetime import UTC, datetime, timedelta


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() == timedelta(0), value
    return parsed


def test_given_a_group_and_a_password_when_reading_their_histories_then_every_date_is_utc_with_its_offset(
    authenticated_admin_client, setup
):
    client = authenticated_admin_client
    before = datetime.now(UTC) - timedelta(seconds=1)
    group = client.post("/api/groups/", json={"name": "Deployments"})
    assert group.status_code == 201, group.text
    group_id = group.json()["id"]
    account = client.post("/api/iam/service-accounts", json={"group_id": group_id, "name": "nightly-deploy"})
    assert account.status_code == 201, account.text
    password = client.post("/api/passwords", json={"name": "deploy-key", "password": "s3cret", "group_id": group_id})
    assert password.status_code == 201, password.text
    password_id = password.json()["id"]
    assert client.get(f"/api/passwords/{password_id}").status_code == 200
    admin_id = client.get("/api/users/me").json()["id"]
    after = datetime.now(UTC) + timedelta(seconds=1)

    listed = next(item for item in client.get("/api/passwords/list").json() if item["id"] == password_id)
    dates = {
        "group history": [e["occurred_on"] for e in client.get(f"/api/groups/{group_id}/events").json()["events"]],
        "password history": [
            e["occurred_on"] for e in client.get(f"/api/passwords/{password_id}/events").json()["events"]
        ],
        "actor history": [
            e["occurred_on"] for e in client.get(f"/api/admin/users/{admin_id}/password-events").json()["events"]
        ],
        "password list": [listed["created_at"], listed["last_updated_at"]],
    }

    for source, values in dates.items():
        assert values, f"{source}: no date to check"
        for value in values:
            assert before <= _utc(value) <= after, f"{source}: {value}"
