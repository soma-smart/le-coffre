"""
Complete end-to-end test for password management workflow.

This consolidated test covers the entire password lifecycle including:
- CRUD operations (Create, Read, Update, Delete)
- List passwords by folder
- Sharing and unsharing with other users
- Group-based sharing
- Access control verification
- Event logging
- Access listing
- Timestamp tracking (created_at, last_updated_at)
- Time-limited sharing: share with a deadline, retime it, lift it
"""

import time
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt

STRONG_PASSWORD = "StrongP@ssw0rd123"
LOGIN = "My Login"
URL = "http://example.com"


def iso(moment: datetime) -> str:
    """Serialise a deadline the way the API expects it."""
    return moment.astimezone(UTC).isoformat()


def create_shared_password(admin_client, group_id: str, name: str) -> str:
    """Create a password owned by group_id and return its id."""
    response = admin_client.post(
        "/api/passwords",
        json={"name": name, "password": STRONG_PASSWORD, "folder": "Shared", "group_id": group_id},
    )
    assert response.status_code == 201
    return response.json()["id"]


def get_user_id_from_token(token: str) -> str:
    """Extract user_id from JWT token"""
    decoded = jwt.decode(token, options={"verify_signature": False})
    return decoded["user_id"]


def test_complete_password_management_workflow(client_factory, setup, configured_sso, sso_user_token):
    """
    Complete workflow covering all password management operations:

    Phase 1: Basic CRUD Operations
    - Create password and verify timestamps
    - Read password
    - Update password and verify timestamp changes
    - List passwords by folder
    - Delete password and verify removal

    Phase 2: Sharing and Access Control
    - Create password for sharing tests
    - Verify user cannot access before sharing
    - Share password with another user
    - Verify shared access
    - List access permissions
    - Unshare password
    - Verify access revoked

    Phase 8: Time-Limited Sharing
    - Share with a deadline, seen by the recipient but not the owner
    - Extend it, then lift it entirely
    - Reject a past deadline, a missing share, and a non-owner retiming

    Phase 3: Group-Based Sharing
    - Create a group
    - Add user to group as member
    - Share password with group
    - Verify group member access

    Phase 4: Event Logging
    - Verify all operations generate events
    - Check event ordering and types

    Phase 5: Authorization Tests
    - Verify authentication is required
    - Verify non-existent resource handling

    Phase 6: Accessible Group IDs in List Response
    - Owner-only password has only owner group in accessible_group_ids
    - Password shared with a second group has both groups in accessible_group_ids
    - Admin viewing a password they don't belong to sees only the owner group

    Phase 7: Admin Password Statistics
    - Admin gets password_count via GET /passwords/statistics
    - Count increments on password creation
    - Non-admin gets 403, unauthenticated gets 401
    """
    # Create separate clients for admin and SSO user
    admin_client = client_factory()
    sso_client = client_factory()
    unauthenticated_client = client_factory()

    # Register and login admin
    admin_data = {
        "email": "admin@example.com",
        "password": "admin-password-123",
        "display_name": "System Administrator",
    }
    admin_client.post("/api/auth/register-admin", json=admin_data)
    admin_client.post(
        "/api/auth/login",
        json={"email": "admin@example.com", "password": "admin-password-123"},
    )

    # Login SSO user
    sso_client.cookies.set("access_token", sso_user_token["token"])

    # Get admin's personal group ID and user ID
    admin_response = admin_client.get("/api/users/me")
    assert admin_response.status_code == 200
    admin_group_id = admin_response.json()["personal_group_id"]
    admin_user_id = admin_response.json()["id"]

    # Get SSO user's personal group ID and user ID
    sso_user_response = sso_client.get("/api/users/me")
    assert sso_user_response.status_code == 200
    sso_user_group_id = sso_user_response.json()["personal_group_id"]
    sso_user_id = sso_user_response.json()["id"]

    # ===================================================================
    # PHASE 1: BASIC CRUD OPERATIONS
    # ===================================================================

    print("\n=== PHASE 1: BASIC CRUD OPERATIONS ===")

    # Step 1.1: CREATE - Create a password and verify timestamps
    print("Step 1.1: Creating password...")
    create_response = admin_client.post(
        "/api/passwords",
        json={
            "name": "Test Password",
            "password": STRONG_PASSWORD,
            "folder": "Work",
            "group_id": admin_group_id,
            "login": LOGIN,
            "url": URL,
        },
    )
    assert create_response.status_code == 201
    password_id = create_response.json()["id"]
    print(f"✓ Password created with ID: {password_id}")

    # Step 1.2: READ - Verify password was created with timestamps
    print("Step 1.2: Reading password and checking timestamps...")
    get_response = admin_client.get(f"/api/passwords/{password_id}")
    assert get_response.status_code == 200
    assert get_response.json()["password"] == STRONG_PASSWORD

    list_meta_response = admin_client.get("/api/passwords/list")
    assert list_meta_response.status_code == 200
    password_meta = next(p for p in list_meta_response.json() if p["id"] == password_id)
    assert password_meta["name"] == "Test Password"
    assert password_meta["folder"] == "Work"
    assert password_meta["login"] == LOGIN
    assert password_meta["url"] == URL

    # Verify timestamps exist and are valid
    assert "created_at" in password_meta
    assert password_meta["created_at"] is not None
    assert "last_updated_at" in password_meta
    assert password_meta["last_updated_at"] is not None

    original_created_at = password_meta["created_at"]
    original_updated_at = password_meta["last_updated_at"]
    print(f"✓ Password retrieved with created_at: {original_created_at}")
    print(f"✓ Password retrieved with last_updated_at: {original_updated_at}")

    # Small delay to ensure timestamp will be different after update
    time.sleep(0.1)

    # Step 1.3: UPDATE - Update the password and verify timestamp changes
    print("Step 1.3: Updating password...")
    update_response = admin_client.put(
        f"/api/passwords/{password_id}",
        json={
            "name": "Updated Password",
            "password": "NewStrongP@ssw0rd!",
            "folder": "Personal",
            "login": "NEW " + LOGIN,
            "url": "http://new.example.com",
        },
    )
    assert update_response.status_code == 201
    print("✓ Password updated successfully")

    # Step 1.4: READ AFTER UPDATE - Verify update and timestamp changes
    print("Step 1.4: Verifying update and timestamp changes...")
    get_updated = admin_client.get(f"/api/passwords/{password_id}")
    assert get_updated.status_code == 200
    assert get_updated.json()["password"] == "NewStrongP@ssw0rd!"

    list_updated_response = admin_client.get("/api/passwords/list")
    assert list_updated_response.status_code == 200
    updated_meta = next(p for p in list_updated_response.json() if p["id"] == password_id)
    assert updated_meta["name"] == "Updated Password"
    assert updated_meta["folder"] == "Personal"
    assert updated_meta["login"] == "NEW " + LOGIN
    assert updated_meta["url"] == "http://new.example.com"

    # Verify timestamps: created_at should stay same, last_updated_at should change
    assert updated_meta["created_at"] == original_created_at, "created_at should not change after update"
    assert updated_meta["last_updated_at"] != original_updated_at, "last_updated_at should change after update"
    assert updated_meta["last_updated_at"] > original_updated_at, "last_updated_at should be more recent"

    print(f"✓ created_at unchanged: {updated_meta['created_at']}")
    print(f"✓ last_updated_at changed: {updated_meta['last_updated_at']}")

    # Step 1.5: CREATE MORE PASSWORDS - Create additional passwords for list testing
    print("Step 1.5: Creating additional passwords for folder listing...")
    for i in range(2, 4):
        response = admin_client.post(
            "/api/passwords",
            json={
                "name": f"Test Password {i}",
                "password": f"StrongP@ssw0rd{i}!",
                "folder": "Work",
                "login": f"user{i}",
                "url": f"http://example_{i}.com",
                "group_id": admin_group_id,
            },
        )
        assert response.status_code == 201
    print("✓ Additional passwords created")

    # Step 1.6: LIST PASSWORDS - Verify list includes all passwords with timestamps
    print("Step 1.6: Listing passwords by folder...")
    list_response = admin_client.get("/api/passwords/list?folder=Work")
    assert list_response.status_code == 200
    passwords = list_response.json()
    assert len(passwords) >= 2, "Should have at least 2 passwords in Work folder"

    # Verify each password has timestamps
    for password in passwords:
        assert "created_at" in password, "Each password should have created_at"
        assert password["created_at"] is not None
        assert "last_updated_at" in password, "Each password should have last_updated_at"
        assert password["last_updated_at"] is not None

    print(f"✓ Found {len(passwords)} passwords in 'Work' folder with timestamps")

    # Step 1.7: LIST NON-EXISTENT FOLDER - Verify 404 for non-existent folder
    print("Step 1.7: Testing non-existent folder...")
    list_404_response = admin_client.get("/api/passwords/list?folder=NonExistent")
    assert list_404_response.status_code == 404
    print("✓ Non-existent folder returns 404 as expected")

    # Step 1.8: DELETE - Delete the updated password
    print("Step 1.8: Deleting password...")
    delete_response = admin_client.delete(f"/api/passwords/{password_id}")
    assert delete_response.status_code == 204
    print("✓ Password deleted successfully")

    # Step 1.9: VERIFY DELETED - Confirm password no longer exists
    print("Step 1.9: Verifying password was deleted...")
    get_deleted = admin_client.get(f"/api/passwords/{password_id}")
    assert get_deleted.status_code == 404
    print("✓ Password confirmed deleted (404)")

    # Step 1.10: SSO USER CREATES THEIR OWN PASSWORD
    print("Step 1.10: SSO user creates their own password...")
    sso_create_response = sso_client.post(
        "/api/passwords",
        json={
            "name": "SSO User Password",
            "password": STRONG_PASSWORD,
            "folder": "Work",
            "group_id": sso_user_group_id,
        },
    )
    assert sso_create_response.status_code == 201
    sso_password_id = sso_create_response.json()["id"]
    print(f"✓ SSO user password created: {sso_password_id}")

    # Step 1.11: ADMIN LISTS ALL PASSWORDS
    # Admin should see every password regardless of ownership.
    # Passwords the admin owns → can_read=True, can_write=True.
    # Passwords the admin has no group access to → can_read=False, can_write=False.
    print("Step 1.11: Admin lists all passwords (should see all, with access flags reflecting group membership)...")
    admin_list_response = admin_client.get("/api/passwords/list")
    assert admin_list_response.status_code == 200
    admin_passwords = admin_list_response.json()

    all_ids = [p["id"] for p in admin_passwords]
    assert sso_password_id in all_ids, "Admin should see SSO user's password"

    sso_password_entry = next(p for p in admin_passwords if p["id"] == sso_password_id)
    assert sso_password_entry["can_read"] is False, "Admin should have can_read=False for SSO user's password"
    assert sso_password_entry["can_write"] is False, "Admin should have can_write=False for SSO user's password"

    admin_owned = [p for p in admin_passwords if p["id"] != sso_password_id]
    for p in admin_owned:
        assert p["can_read"] is True, f"Admin password {p['id']} (owned by admin) should have can_read=True"
        assert p["can_write"] is True, f"Admin password {p['id']} (owned by admin) should have can_write=True"
    print(
        f"✓ Admin sees {len(admin_passwords)} passwords, own passwords with full access and SSO user's password with no access"
    )

    # Step 1.12: SSO USER LISTS THEIR OWN PASSWORDS
    # Regular user should only see their own passwords, with correct permission flags
    print("Step 1.12: SSO user lists their own passwords (can_read=True, can_write=True)...")
    sso_list_response = sso_client.get("/api/passwords/list")
    assert sso_list_response.status_code == 200
    sso_passwords = sso_list_response.json()

    sso_password_ids = [p["id"] for p in sso_passwords]
    assert sso_password_id in sso_password_ids, "SSO user should see their own password"
    for p in sso_passwords:
        assert p["can_read"] is True, f"SSO user password {p['id']} should have can_read=True"
        assert p["can_write"] is True, f"SSO user password {p['id']} should have can_write=True"
    print(f"✓ SSO user sees {len(sso_passwords)} password(s), all with can_read=True and can_write=True")

    # ===================================================================
    # PHASE 2: SHARING AND ACCESS CONTROL
    # ===================================================================

    print("\n=== PHASE 2: SHARING AND ACCESS CONTROL ===")

    # Step 2.1: CREATE - Create a new password for sharing tests
    print("Step 2.1: Creating password for sharing tests...")
    create_share_response = admin_client.post(
        "/api/passwords",
        json={
            "name": "Shared Test Password",
            "password": STRONG_PASSWORD,
            "folder": "Shared",
            "group_id": admin_group_id,
            "login": LOGIN,
            "url": URL,
        },
    )
    assert create_share_response.status_code == 201
    shared_password_id = create_share_response.json()["id"]
    print(f"✓ Password created for sharing: {shared_password_id}")

    # Step 2.2: VERIFY OWNER ACCESS
    print("Step 2.2: Verifying owner can access password...")
    get_owner_response = admin_client.get(f"/api/passwords/{shared_password_id}")
    assert get_owner_response.status_code == 200
    assert get_owner_response.json()["password"] == STRONG_PASSWORD
    print("✓ Owner has access")

    # Step 2.3: VERIFY NO ACCESS BEFORE SHARING
    print("Step 2.3: Verifying SSO user cannot access before sharing...")
    get_before_share = sso_client.get(f"/api/passwords/{shared_password_id}")
    assert get_before_share.status_code == 404
    print("✓ SSO user correctly denied access (404)")

    # Step 2.4: LIST ACCESS - Should show only owner
    print("Step 2.4: Listing access (should show only owner)...")
    list_access_response = admin_client.get(f"/api/passwords/{shared_password_id}/access")
    assert list_access_response.status_code == 200
    access_data = list_access_response.json()
    assert access_data["resource_id"] == shared_password_id
    assert len(access_data["user_access_list"]) == 1
    assert len(access_data["group_access_list"]) == 1

    owner_group_access = access_data["group_access_list"][0]
    assert owner_group_access["role"] == "owner"

    user_access = access_data["user_access_list"][0]
    assert user_access["user_id"] == admin_user_id
    assert user_access["role_in_group"] == "owner"
    assert user_access["group_role"] == "owner"
    assert user_access["group_id"] == owner_group_access["group_id"]
    print("✓ Only owner in access list")

    # Step 2.5: NON-OWNER CANNOT LIST ACCESS
    print("Step 2.5: Verifying non-owner cannot list access...")
    list_access_non_owner = sso_client.get(f"/api/passwords/{shared_password_id}/access")
    assert list_access_non_owner.status_code == 403
    print("✓ Non-owner correctly denied permission to list access (403)")

    # Step 2.6: SHARE PASSWORD
    print("Step 2.6: Sharing password with SSO user...")
    share_response = admin_client.post(
        f"/api/passwords/{shared_password_id}/share",
        json={"group_id": sso_user_group_id},
    )
    assert share_response.status_code == 201
    assert "successfully shared" in share_response.json()["message"]
    print("✓ Password shared successfully")

    # Step 2.7: VERIFY SHARED ACCESS
    print("Step 2.7: Verifying SSO user can now access password...")
    get_after_share = sso_client.get(f"/api/passwords/{shared_password_id}")
    assert get_after_share.status_code == 200
    assert get_after_share.json()["password"] == STRONG_PASSWORD

    sso_list_meta = sso_client.get("/api/passwords/list")
    assert sso_list_meta.status_code == 200
    shared_meta = next(p for p in sso_list_meta.json() if p["id"] == shared_password_id)
    assert shared_meta["name"] == "Shared Test Password"
    assert shared_meta["login"] == LOGIN
    assert shared_meta["url"] == URL
    print("✓ SSO user can access shared password")

    # Step 2.8: LIST ACCESS AFTER SHARING - Should show owner + shared user
    print("Step 2.8: Listing access after sharing...")
    list_access_after = admin_client.get(f"/api/passwords/{shared_password_id}/access")
    assert list_access_after.status_code == 200
    access_data_shared = list_access_after.json()
    assert len(access_data_shared["user_access_list"]) == 2
    assert len(access_data_shared["group_access_list"]) == 2

    # One group owns the password, the other is shared (member).
    group_roles = sorted(g["role"] for g in access_data_shared["group_access_list"])
    assert group_roles == ["member", "owner"]

    # Both users appear, each linked to the group that grants them access.
    links_by_user = {u["user_id"]: u for u in access_data_shared["user_access_list"]}
    assert admin_user_id in links_by_user
    assert sso_user_id in links_by_user
    assert links_by_user[admin_user_id]["group_role"] == "owner"
    assert links_by_user[sso_user_id]["group_role"] == "member"
    print("✓ Both owner (via owner group) and shared user (via member group) in access list")

    # Step 2.9: UNSHARE PASSWORD
    print("Step 2.9: Unsharing password from SSO user...")
    unshare_response = admin_client.delete(f"/api/passwords/{shared_password_id}/share/{sso_user_group_id}")
    assert unshare_response.status_code == 204
    print("✓ Password unshared successfully")

    # Step 2.10: VERIFY ACCESS REVOKED
    print("Step 2.10: Verifying SSO user access was revoked...")
    get_after_unshare = sso_client.get(f"/api/passwords/{shared_password_id}")
    assert get_after_unshare.status_code == 404
    print("✓ SSO user correctly denied access after unshare (404)")

    # Step 2.11: VERIFY OWNER STILL HAS ACCESS
    print("Step 2.11: Verifying owner still has access...")
    get_owner_final = admin_client.get(f"/api/passwords/{shared_password_id}")
    assert get_owner_final.status_code == 200
    print("✓ Owner still has access")

    # ===================================================================
    # PHASE 3: GROUP-BASED SHARING
    # ===================================================================

    print("\n=== PHASE 3: GROUP-BASED SHARING ===")

    # Step 3.1: CREATE GROUP
    print("Step 3.1: Creating a group...")
    group_data = {"name": "Engineering Team"}
    create_group_response = admin_client.post("/api/groups/", json=group_data)
    assert create_group_response.status_code == 201
    group = create_group_response.json()
    group_id = group["id"]
    print(f"✓ Group created: {group['name']} ({group_id})")

    # Step 3.2: ADD MEMBER TO GROUP
    print("Step 3.2: Adding SSO user to group as member...")
    add_member_data = {"user_id": sso_user_id}
    add_member_response = admin_client.post(f"/api/groups/{group_id}/members", json=add_member_data)
    assert add_member_response.status_code == 201
    print("✓ SSO user added to group")

    # Step 3.3: VERIFY NO ACCESS BEFORE GROUP SHARE
    print("Step 3.3: Verifying SSO user cannot access password...")
    get_before_group_share = sso_client.get(f"/api/passwords/{shared_password_id}")
    assert get_before_group_share.status_code == 404
    print("✓ SSO user correctly denied access (404)")

    # Step 3.4: SHARE WITH GROUP
    print("Step 3.4: Sharing password with group...")
    share_group_response = admin_client.post(
        f"/api/passwords/{shared_password_id}/share",
        json={"group_id": group_id},
    )
    assert share_group_response.status_code == 201
    print("✓ Password shared with group")

    # Step 3.5: VERIFY GROUP MEMBER ACCESS
    print("Step 3.5: Verifying group member can access password...")
    get_after_group_share = sso_client.get(f"/api/passwords/{shared_password_id}")
    assert get_after_group_share.status_code == 200
    assert get_after_group_share.json()["password"] == STRONG_PASSWORD

    group_member_list = sso_client.get("/api/passwords/list")
    assert group_member_list.status_code == 200
    group_shared_meta = next(p for p in group_member_list.json() if p["id"] == shared_password_id)
    assert group_shared_meta["name"] == "Shared Test Password"
    assert group_shared_meta["login"] == LOGIN
    assert group_shared_meta["url"] == URL
    print("✓ Group member can access shared password")

    # ===================================================================
    # PHASE 4: EVENT LOGGING
    # ===================================================================

    print("\n=== PHASE 4: EVENT LOGGING ===")

    # Step 4.1: LIST EVENTS
    print("Step 4.1: Listing password events...")
    events_response = admin_client.get(f"/api/passwords/{shared_password_id}/events")
    assert events_response.status_code == 200
    events = events_response.json()["events"]

    # Should have: created, accessed (multiple), shared (multiple), unshared
    assert len(events) >= 4, f"Expected at least 4 events, got {len(events)}"
    print(f"✓ Found {len(events)} events")

    # Step 4.2: VERIFY EVENT TYPES
    print("Step 4.2: Verifying event types...")
    event_types = [event["event_type"] for event in events]
    assert "PasswordCreatedEvent" in event_types
    assert "PasswordAccessedEvent" in event_types
    assert "PasswordSharedEvent" in event_types
    print("✓ All expected event types present")

    # Step 4.3: VERIFY EVENT ORDERING (reverse chronological)
    print("Step 4.3: Verifying event ordering...")
    for i in range(len(events) - 1):
        assert events[i]["occurred_on"] >= events[i + 1]["occurred_on"], (
            "Events should be in reverse chronological order"
        )
    print("✓ Events correctly ordered (most recent first)")

    # Step 4.4: VERIFY EVENT STRUCTURE
    print("Step 4.4: Verifying event structure...")
    for event in events:
        assert "event_id" in event
        assert "event_type" in event
        assert "occurred_on" in event
        assert "actor_principal_id" in event
        assert "event_data" in event
    print("✓ All events have required fields")

    # ===================================================================
    # PHASE 5: AUTHORIZATION TESTS
    # ===================================================================

    print("\n=== PHASE 5: AUTHORIZATION TESTS ===")

    # Step 5.1: AUTHENTICATION REQUIRED - CREATE
    print("Step 5.1: Verifying authentication required for create...")
    unauth_create = unauthenticated_client.post(
        "/api/passwords",
        json={
            "name": "Unauthorized",
            "password": "test",
            "login": LOGIN,
            "url": URL,
            "group_id": admin_group_id,
        },
    )
    assert unauth_create.status_code == 401
    print("✓ Unauthenticated create correctly rejected (401)")

    # Step 5.2: AUTHENTICATION REQUIRED - READ
    print("Step 5.2: Verifying authentication required for read...")
    unauth_read = unauthenticated_client.get(f"/api/passwords/{shared_password_id}")
    assert unauth_read.status_code == 401
    print("✓ Unauthenticated read correctly rejected (401)")

    # Step 5.3: AUTHENTICATION REQUIRED - UPDATE
    print("Step 5.3: Verifying authentication required for update...")
    unauth_update = unauthenticated_client.put(
        f"/api/passwords/{shared_password_id}",
        json={
            "name": "Unauthorized",
            "password": "test",
            "folder": "test",
            "login": LOGIN,
            "url": URL,
        },
    )
    assert unauth_update.status_code == 401
    print("✓ Unauthenticated update correctly rejected (401)")

    # Step 5.4: AUTHENTICATION REQUIRED - DELETE
    print("Step 5.4: Verifying authentication required for delete...")
    unauth_delete = unauthenticated_client.delete(f"/api/passwords/{shared_password_id}")
    assert unauth_delete.status_code == 401
    print("✓ Unauthenticated delete correctly rejected (401)")

    # Step 5.5: NON-EXISTENT PASSWORD - UPDATE
    print("Step 5.5: Verifying 404 for non-existent password update...")
    nonexistent_id = str(UUID("7d742e0e-bb76-4728-83ef-8d546d7c62e7"))
    update_404 = admin_client.put(
        f"/api/passwords/{nonexistent_id}",
        json={
            "name": "Test",
            "password": "test",
            "folder": "test",
            "login": LOGIN,
            "url": URL,
        },
    )
    assert update_404.status_code == 404
    print("✓ Update non-existent password returns 404")

    # Step 5.6: NON-EXISTENT PASSWORD - DELETE
    print("Step 5.6: Verifying 404 for non-existent password delete...")
    delete_404 = admin_client.delete(f"/api/passwords/{nonexistent_id}")
    assert delete_404.status_code == 404
    print("✓ Delete non-existent password returns 404")

    # ===================================================================
    # PHASE 6: ACCESSIBLE GROUP IDS IN LIST RESPONSE
    # ===================================================================

    print("\n=== PHASE 6: ACCESSIBLE GROUP IDS IN LIST RESPONSE ===")

    # Step 6.1: CREATE A FRESH PASSWORD OWNED BY ADMIN
    print("Step 6.1: Creating a fresh password owned exclusively by admin...")
    create_agid_response = admin_client.post(
        "/api/passwords",
        json={
            "name": "AGID Test Password",
            "password": STRONG_PASSWORD,
            "folder": "AGID",
            "group_id": admin_group_id,
        },
    )
    assert create_agid_response.status_code == 201
    agid_password_id = create_agid_response.json()["id"]
    print(f"✓ Password created: {agid_password_id}")

    # Step 6.2: VERIFY OWNER-ONLY accessible_group_ids
    print("Step 6.2: Verifying accessible_group_ids contains only the owner group...")
    list_agid_response = admin_client.get("/api/passwords/list?folder=AGID")
    assert list_agid_response.status_code == 200
    agid_entries = list_agid_response.json()
    agid_entry = next(p for p in agid_entries if p["id"] == agid_password_id)

    assert "accessible_group_ids" in agid_entry, "accessible_group_ids must be present in list response"
    assert agid_entry["group_id"] == admin_group_id
    assert set(agid_entry["accessible_group_ids"]) == {admin_group_id}, (
        f"Expected only owner group, got {agid_entry['accessible_group_ids']}"
    )
    print(f"✓ accessible_group_ids = {agid_entry['accessible_group_ids']} (owner group only)")

    # Step 6.3: SHARE WITH SSO USER GROUP AND VERIFY BOTH GROUPS APPEAR
    print("Step 6.3: Sharing password with SSO user's group and re-listing...")
    share_agid_response = admin_client.post(
        f"/api/passwords/{agid_password_id}/share",
        json={"group_id": sso_user_group_id},
    )
    assert share_agid_response.status_code == 201

    list_after_share_response = admin_client.get("/api/passwords/list?folder=AGID")
    assert list_after_share_response.status_code == 200
    agid_shared_entries = list_after_share_response.json()
    agid_shared_entry = next(p for p in agid_shared_entries if p["id"] == agid_password_id)

    assert set(agid_shared_entry["accessible_group_ids"]) == {
        admin_group_id,
        sso_user_group_id,
    }, f"Expected owner + shared group, got {agid_shared_entry['accessible_group_ids']}"
    print(f"✓ accessible_group_ids = {agid_shared_entry['accessible_group_ids']} (owner + shared group)")

    # Step 6.4: SSO USER SEES THE SHARED PASSWORD UNDER THEIR GROUP
    print("Step 6.4: SSO user lists passwords and sees the shared password with correct accessible_group_ids...")
    sso_list_agid_response = sso_client.get("/api/passwords/list?folder=AGID")
    assert sso_list_agid_response.status_code == 200
    sso_agid_entries = sso_list_agid_response.json()
    sso_agid_entry = next((p for p in sso_agid_entries if p["id"] == agid_password_id), None)
    assert sso_agid_entry is not None, "SSO user should see the shared password"
    assert set(sso_agid_entry["accessible_group_ids"]) == {
        admin_group_id,
        sso_user_group_id,
    }, f"SSO user should see both groups, got {sso_agid_entry['accessible_group_ids']}"
    assert sso_agid_entry["can_read"] is True
    assert sso_agid_entry["can_write"] is False
    print(f"✓ SSO user sees accessible_group_ids = {sso_agid_entry['accessible_group_ids']}")

    # Step 6.5: ADMIN WITH NO GROUP ACCESS SEES ONLY OWNER GROUP
    print("Step 6.5: Admin (no group membership) sees only owner group in accessible_group_ids...")
    # Create a second admin-owned password that is NOT shared with admin
    create_other_response = sso_client.post(
        "/api/passwords",
        json={
            "name": "SSO Exclusive Password",
            "password": STRONG_PASSWORD,
            "folder": "AGID",
            "group_id": sso_user_group_id,
        },
    )
    assert create_other_response.status_code == 201
    sso_exclusive_id = create_other_response.json()["id"]

    admin_full_list = admin_client.get("/api/passwords/list?folder=AGID")
    assert admin_full_list.status_code == 200
    admin_agid_entries = admin_full_list.json()
    sso_exclusive_entry = next(p for p in admin_agid_entries if p["id"] == sso_exclusive_id)

    assert sso_exclusive_entry["can_read"] is False
    assert sso_exclusive_entry["can_write"] is False
    assert set(sso_exclusive_entry["accessible_group_ids"]) == {sso_user_group_id}, (
        f"Admin should see only owner group for unshared password, got {sso_exclusive_entry['accessible_group_ids']}"
    )
    print(
        f"✓ Admin sees accessible_group_ids = {sso_exclusive_entry['accessible_group_ids']} (owner group only, no personal access)"
    )

    # ===================================================================
    # PHASE 7: ADMIN PASSWORD STATISTICS
    # ===================================================================

    print("\n=== PHASE 7: ADMIN PASSWORD STATISTICS ===")

    # Step 7.1: Admin gets password statistics
    print("Step 7.1: Getting password statistics as admin...")
    stats_response = admin_client.get("/api/passwords/statistics")
    assert stats_response.status_code == 200
    stats_data = stats_response.json()
    assert "password_count" in stats_data
    initial_password_count = stats_data["password_count"]
    assert isinstance(initial_password_count, int) and initial_password_count >= 0
    print(f"✓ Admin statistics returned: password_count={initial_password_count}")

    # Step 7.2: Creating a new password increments password_count by 1
    print("Step 7.2: Verifying password_count increments on creation...")
    create_stat_password_response = admin_client.post(
        "/api/passwords",
        json={
            "name": "Stats Test Password",
            "password": STRONG_PASSWORD,
            "folder": "Stats",
            "group_id": admin_group_id,
        },
    )
    assert create_stat_password_response.status_code == 201
    stats_after_create = admin_client.get("/api/passwords/statistics")
    assert stats_after_create.status_code == 200
    assert stats_after_create.json()["password_count"] == initial_password_count + 1
    print(f"✓ password_count incremented to {initial_password_count + 1}")

    # Step 7.3: Non-admin (SSO user) gets 403
    print("Step 7.3: Verifying non-admin gets 403...")
    non_admin_stats = sso_client.get("/api/passwords/statistics")
    assert non_admin_stats.status_code == 403
    print("✓ Non-admin correctly rejected (403)")

    # Step 7.4: Unauthenticated user gets 401
    print("Step 7.4: Verifying unauthenticated gets 401...")
    unauth_stats = unauthenticated_client.get("/api/passwords/statistics")
    assert unauth_stats.status_code == 401
    print("✓ Unauthenticated correctly rejected (401)")

    # ===================================================================
    # PHASE 8: TIME-LIMITED SHARING
    # ===================================================================

    print("\n=== PHASE 8: TIME-LIMITED SHARING ===")

    # Expiry is driven by the server clock, so this cannot fast-forward past a
    # deadline without reaching around the API. Losing access at the deadline is
    # covered by the use-case unit tests, which own a fake clock.
    temporary_password_id = create_shared_password(admin_client, admin_group_id, "Contractor Access")

    now = datetime.now(UTC)
    in_one_hour = now + timedelta(hours=1)

    share_response = admin_client.post(
        f"/api/passwords/{temporary_password_id}/share",
        json={"group_id": sso_user_group_id, "expires_at": iso(in_one_hour)},
    )
    assert share_response.status_code == 201
    print("✓ Password shared with a one-hour deadline")

    # The recipient can read it, and is told when their access lapses
    assert sso_client.get(f"/api/passwords/{temporary_password_id}").status_code == 200
    recipient_entry = next(p for p in sso_client.get("/api/passwords/list").json() if p["id"] == temporary_password_id)
    assert datetime.fromisoformat(recipient_entry["access_expires_at"]) == in_one_hour
    assert recipient_entry["can_write"] is False

    # The owner's own access never lapses
    owner_entry = next(p for p in admin_client.get("/api/passwords/list").json() if p["id"] == temporary_password_id)
    assert owner_entry["access_expires_at"] is None
    print("✓ Deadline visible to the recipient, absent for the owner")

    # The deadline shows up on the access panel, against the shared group only
    access = admin_client.get(f"/api/passwords/{temporary_password_id}/access").json()
    shared_group = next(g for g in access["group_access_list"] if g["group_id"] == sso_user_group_id)
    owner_group = next(g for g in access["group_access_list"] if g["group_id"] == admin_group_id)
    assert datetime.fromisoformat(shared_group["expires_at"]) == in_one_hour
    assert owner_group["expires_at"] is None
    shared_user = next(u for u in access["user_access_list"] if u["group_id"] == sso_user_group_id)
    assert datetime.fromisoformat(shared_user["expires_at"]) == in_one_hour

    # Extend it
    in_a_month = now + timedelta(days=30)
    extend_response = admin_client.patch(
        f"/api/passwords/{temporary_password_id}/share/{sso_user_group_id}",
        json={"expires_at": iso(in_a_month)},
    )
    assert extend_response.status_code == 204
    access = admin_client.get(f"/api/passwords/{temporary_password_id}/access").json()
    shared_group = next(g for g in access["group_access_list"] if g["group_id"] == sso_user_group_id)
    assert datetime.fromisoformat(shared_group["expires_at"]) == in_a_month
    print("✓ Deadline extended")

    # Make it permanent
    permanent_response = admin_client.patch(
        f"/api/passwords/{temporary_password_id}/share/{sso_user_group_id}",
        json={"expires_at": None},
    )
    assert permanent_response.status_code == 204
    access = admin_client.get(f"/api/passwords/{temporary_password_id}/access").json()
    shared_group = next(g for g in access["group_access_list"] if g["group_id"] == sso_user_group_id)
    assert shared_group["expires_at"] is None
    assert sso_client.get(f"/api/passwords/{temporary_password_id}").status_code == 200
    print("✓ Deadline lifted, access kept")

    # Revoking still works on a share that went through the temporary path
    revoke = admin_client.delete(f"/api/passwords/{temporary_password_id}/share/{sso_user_group_id}")
    assert revoke.status_code == 204
    assert sso_client.get(f"/api/passwords/{temporary_password_id}").status_code == 404
    print("✓ Share revoked")

    # A deadline in the past is refused, and grants nothing
    rejected_password_id = create_shared_password(admin_client, admin_group_id, "Bad Deadlines")
    past = admin_client.post(
        f"/api/passwords/{rejected_password_id}/share",
        json={"group_id": sso_user_group_id, "expires_at": iso(now - timedelta(minutes=5))},
    )
    assert past.status_code == 400
    assert sso_client.get(f"/api/passwords/{rejected_password_id}").status_code == 404

    # A deadline years out is fine: sharing permanently is already unbounded,
    # so refusing a long share would only push the owner towards a permanent one.
    far = admin_client.post(
        f"/api/passwords/{rejected_password_id}/share",
        json={"group_id": sso_user_group_id, "expires_at": iso(now + timedelta(days=365 * 5))},
    )
    assert far.status_code == 201
    far_revoke = admin_client.delete(f"/api/passwords/{rejected_password_id}/share/{sso_user_group_id}")
    assert far_revoke.status_code == 204
    print("✓ Past deadline refused, far deadline accepted")

    # Retiming a share that does not exist
    missing = admin_client.patch(
        f"/api/passwords/{rejected_password_id}/share/{sso_user_group_id}",
        json={"expires_at": iso(now + timedelta(days=1))},
    )
    assert missing.status_code == 404

    # A non-owner cannot retime a share
    admin_client.post(
        f"/api/passwords/{rejected_password_id}/share",
        json={"group_id": sso_user_group_id, "expires_at": iso(now + timedelta(days=1))},
    )
    forbidden = sso_client.patch(
        f"/api/passwords/{rejected_password_id}/share/{sso_user_group_id}",
        json={"expires_at": iso(now + timedelta(days=30))},
    )
    assert forbidden.status_code == 403
    print("✓ Missing share 404s, non-owner refused")

    print("\n" + "=" * 70)
    print("ALL TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


def test_emptying_the_folder_moves_the_password_to_the_root_and_keeps_the_list_available(
    authenticated_admin_client, setup
):
    group_id = authenticated_admin_client.get("/api/users/me").json()["personal_group_id"]
    password_id = create_shared_password(authenticated_admin_client, group_id, "Wiki Infra")

    for empty_folder in (None, ""):
        update_response = authenticated_admin_client.put(
            f"/api/passwords/{password_id}",
            json={"name": "Wiki Infra", "folder": empty_folder},
        )
        assert update_response.status_code == 201

        list_response = authenticated_admin_client.get("/api/passwords/list")
        assert list_response.status_code == 200
        listed = next(p for p in list_response.json() if p["id"] == password_id)
        assert listed["folder"] == "default"
