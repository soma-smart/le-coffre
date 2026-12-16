import logging
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from starlette.testclient import TestClient

from identity_access_management_context.application.responses import ValidateUserTokenResponse
from identity_access_management_context.application.services.authentication import TokenAuthenticator
from identity_access_management_context.application.use_cases import (
    AuthenticateTokenUseCase,
    ValidateUserTokenUseCase,
)
from identity_access_management_context.domain.entities import ServiceAccount, TokenCredentialRecord
from identity_access_management_context.domain.exceptions import InvalidTokenException
from identity_access_management_context.domain.value_objects import TokenCredential
from shared_kernel.adapters.primary.dependencies import (
    get_authenticate_token_usecase,
    get_client_ip,
    get_current_principal,
    get_current_service_account,
    get_validate_token_usecase,
)
from shared_kernel.domain.entities import AuthenticatedPrincipal
from tests.fakes import FakeDomainEventPublisher
from tests.identity_access_management_context.unit.fakes import (
    FakeAdminEventRepository,
    FakePrincipalRepository,
    FakeServiceAccountEventRepository,
    FakeServiceAccountRepository,
    FakeTokenCredentialRecordRepository,
    FakeUserRepository,
)
from tests.shared_kernel.fakes import FakeTimeGateway

GROUP_ID = UUID("00000000-0000-0000-0000-0000000000b1")
USER_ID = UUID("00000000-0000-0000-0000-0000000000a1")
VALID_COOKIE = "valid-session-cookie"
CLIENT_IP = "203.0.113.7"


@pytest.fixture
def service_account_and_token():
    account = ServiceAccount.create(group_id=GROUP_ID, name="nightly-backup")
    return account, TokenCredential.generate()


@pytest.fixture
def admin_event_repository():
    return FakeAdminEventRepository()


@pytest.fixture
def client(service_account_and_token, admin_event_repository):
    account, token = service_account_and_token
    service_account_repository = FakeServiceAccountRepository()
    service_account_repository.create([account])
    time_provider = FakeTimeGateway()
    token_credential_record_repository = FakeTokenCredentialRecordRepository()
    token_credential_record_repository.create(
        [
            TokenCredentialRecord(
                principal_id=account.id, token_hash=token.hash, last_used_at=time_provider.get_current_time()
            )
        ]
    )
    authenticate_usecase = AuthenticateTokenUseCase(
        TokenAuthenticator(
            principal_repository=FakePrincipalRepository(FakeUserRepository(), service_account_repository),
            token_credential_record_repository=token_credential_record_repository,
            time_provider=time_provider,
        ),
        token_credential_record_repository,
        service_account_repository,
        FakeServiceAccountEventRepository(),
        FakeDomainEventPublisher(),
        admin_event_repository,
        time_provider,
        300,
        180 * 86400,
    )

    def validate(command):
        if command.jwt_token != VALID_COOKIE:
            raise InvalidTokenException()
        return ValidateUserTokenResponse(
            is_valid=True, user_id=USER_ID, email="alice@example.com", display_name="Alice", roles=[]
        )

    validate_usecase = Mock(spec=ValidateUserTokenUseCase)
    validate_usecase.execute = Mock(side_effect=validate)

    app = FastAPI()

    @app.get("/machine-only")
    def machine_only(service_account: AuthenticatedPrincipal = Depends(get_current_service_account)):
        return {"id": str(service_account.principal_id), "kind": service_account.kind}

    @app.get("/humans-and-machines")
    def humans_and_machines(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
        return {"id": str(principal.principal_id), "kind": principal.kind}

    @app.post("/humans-and-machines")
    def write_as_humans_and_machines(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
        return {"id": str(principal.principal_id), "kind": principal.kind}

    app.dependency_overrides[get_authenticate_token_usecase] = lambda: authenticate_usecase
    app.dependency_overrides[get_validate_token_usecase] = lambda: validate_usecase
    app.dependency_overrides[get_client_ip] = lambda: CLIENT_IP
    return TestClient(app)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ── get_current_service_account ──────────────────────────────────────


def test_given_a_valid_token_when_calling_a_machine_only_route_should_resolve_the_service_account(
    client, service_account_and_token
):
    account, token = service_account_and_token

    response = client.get("/machine-only", headers=_bearer(token.value))

    assert response.status_code == 200
    assert response.json() == {"id": str(account.id), "kind": "service_account"}


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
def test_given_any_casing_of_the_bearer_scheme_when_calling_should_accept_the_token(
    client, service_account_and_token, scheme
):
    _, token = service_account_and_token

    response = client.get("/machine-only", headers={"Authorization": f"{scheme} {token.value}"})

    assert response.status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="missing"),
        pytest.param({"Authorization": "Bearer"}, id="empty"),
        pytest.param({"Authorization": "Bearer short"}, id="malformed"),
        pytest.param({"Authorization": f"Basic {TokenCredential.generate().value}"}, id="wrong-scheme"),
        pytest.param(_bearer(TokenCredential.generate().value), id="unknown"),
    ],
)
def test_given_an_unusable_token_when_calling_a_machine_only_route_should_answer_the_same_401(client, headers):
    response = client.get("/machine-only", headers=headers)

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid token"}
    assert response.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "authorization",
    [
        pytest.param("Bearer", id="empty"),
        pytest.param("Bearer short", id="malformed"),
        pytest.param(f"Basic {TokenCredential.generate().value}", id="wrong-scheme"),
    ],
)
def test_given_a_refused_token_when_calling_should_record_the_failure_with_the_caller_ip(
    client, admin_event_repository, authorization
):
    """A header that is there is audited, even empty: only a missing one is not."""
    client.get("/machine-only", headers={"Authorization": authorization})

    (event,) = admin_event_repository.events
    assert event["event_data"] == {"reason": "malformed_token", "client_ip": CLIENT_IP}


def test_given_no_header_when_calling_a_machine_only_route_should_log_the_reason_without_an_audit_event(
    client, admin_event_repository, caplog
):
    """Not audited: an anonymous client or a misconfigured job would write an event per request."""
    with caplog.at_level(logging.WARNING, logger="shared_kernel.adapters.primary.dependencies"):
        response = client.get("/machine-only")

    assert response.status_code == 401
    assert "reason='missing_token'" in caplog.text
    assert CLIENT_IP in caplog.text
    assert admin_event_repository.events == []


def test_given_only_a_session_cookie_when_calling_a_machine_only_route_should_refuse(client):
    client.cookies.set("access_token", VALID_COOKIE)

    response = client.get("/machine-only")

    assert response.status_code == 401


# ── get_current_principal ────────────────────────────────────────────


def test_given_a_valid_token_when_calling_a_shared_route_should_resolve_a_service_account(
    client, service_account_and_token
):
    account, token = service_account_and_token

    response = client.get("/humans-and-machines", headers=_bearer(token.value))

    assert response.status_code == 200
    assert response.json() == {"id": str(account.id), "kind": "service_account"}


def test_given_a_valid_cookie_when_calling_a_shared_route_should_resolve_a_user(client):
    client.cookies.set("access_token", VALID_COOKIE)

    response = client.get("/humans-and-machines")

    assert response.status_code == 200
    assert response.json() == {"id": str(USER_ID), "kind": "user"}


def test_given_neither_cookie_nor_token_when_calling_a_shared_route_should_refuse_and_ask_for_a_bearer(client):
    response = client.get("/humans-and-machines")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_given_neither_cookie_nor_token_when_calling_a_shared_route_should_log_the_reason_without_an_audit_event(
    client, admin_event_repository, caplog
):
    """Not audited: the web app calls these routes without a cookie at the end of every session."""
    with caplog.at_level(logging.WARNING, logger="shared_kernel.adapters.primary.dependencies"):
        client.get("/humans-and-machines")

    assert "reason='missing_token'" in caplog.text
    assert CLIENT_IP in caplog.text
    assert admin_event_repository.events == []


def test_given_a_service_account_token_when_writing_through_a_shared_route_should_refuse(
    client, service_account_and_token
):
    """Its record is not read-only, as for every service account: the account's kind is what refuses."""
    _, token = service_account_and_token

    response = client.post("/humans-and-machines", headers=_bearer(token.value))

    assert response.status_code == 403
    assert response.json() == {"detail": "This credential is read-only"}


def test_given_a_valid_cookie_when_writing_through_a_shared_route_should_resolve_the_user(client):
    client.cookies.set("access_token", VALID_COOKIE)

    response = client.post("/humans-and-machines")

    assert response.status_code == 200


def test_given_a_valid_cookie_and_a_bad_token_when_calling_a_shared_route_should_resolve_the_user(client):
    """The cookie wins: a token is only looked at when no session cookie is presented."""
    client.cookies.set("access_token", VALID_COOKIE)

    response = client.get("/humans-and-machines", headers=_bearer(TokenCredential.generate().value))

    assert response.json() == {"id": str(USER_ID), "kind": "user"}


def test_given_an_invalid_cookie_and_a_valid_token_when_calling_a_shared_route_should_not_fall_back_to_the_token(
    client, service_account_and_token
):
    """A bad cookie is fatal: a token must not rescue an expired session."""
    _, token = service_account_and_token
    client.cookies.set("access_token", "expired-cookie")

    response = client.get("/humans-and-machines", headers=_bearer(token.value))

    assert response.status_code == 401
