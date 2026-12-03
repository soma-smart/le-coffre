"""How the service account routes answer failures coming out of a use case.

A mapped domain error becomes its HTTP status; anything else is logged and
sanitised into a 500 rather than escaping the handler.
"""

import logging
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from identity_access_management_context.adapters.primary.fastapi.app_dependencies import (
    get_list_service_accounts_usecase,
    get_service_account_me_usecase,
)
from identity_access_management_context.adapters.primary.fastapi.routes.service_account.list import (
    router as service_account_list_router,
)
from identity_access_management_context.adapters.primary.fastapi.routes.service_account.me import (
    router as service_account_me_router,
)
from identity_access_management_context.domain.exceptions import (
    GroupNotFoundException,
    ServiceAccountNotFoundException,
)
from shared_kernel.adapters.primary.dependencies import get_current_service_account, get_current_user
from shared_kernel.domain.entities import AuthenticatedPrincipal, ValidatedUser

BASE = "/iam/service-accounts"


class _FailingUseCase:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def execute(self, *_args, **_kwargs):
        raise self._error


def _client(error: Exception) -> TestClient:
    app = FastAPI()

    async def current_user_override() -> ValidatedUser:
        return ValidatedUser(
            user_id=UUID("11111111-1111-1111-1111-111111111111"),
            email="owner@example.com",
            display_name="Owner",
            roles=["USER"],
        )

    app.dependency_overrides[get_current_user] = current_user_override
    app.dependency_overrides[get_list_service_accounts_usecase] = lambda: _FailingUseCase(error)
    app.include_router(service_account_list_router)
    return TestClient(app)


def test_given_a_mapped_domain_error_when_listing_should_return_its_status():
    group_id = uuid4()

    with _client(GroupNotFoundException(group_id)) as client:
        response = client.get(BASE, params={"group_id": str(group_id)})

    assert response.status_code == 404
    assert str(group_id) in response.json()["detail"]


def test_given_an_unmapped_error_when_listing_should_log_it_and_return_a_sanitised_500(
    caplog: pytest.LogCaptureFixture,
):
    with caplog.at_level(logging.ERROR), _client(RuntimeError("connection reset by peer")) as client:
        response = client.get(BASE, params={"group_id": str(uuid4())})

    assert response.status_code == 500
    assert response.json()["detail"] == "Internal server error"
    assert "connection reset by peer" not in response.text
    assert "Unexpected error in list service accounts" in caplog.text
    assert "connection reset by peer" in caplog.text, "the original failure must reach the logs"


def _me_client(error: Exception) -> TestClient:
    app = FastAPI()
    app.dependency_overrides[get_current_service_account] = lambda: AuthenticatedPrincipal(
        principal_id=uuid4(), kind="service_account"
    )
    app.dependency_overrides[get_service_account_me_usecase] = lambda: _FailingUseCase(error)
    app.include_router(service_account_me_router)
    return TestClient(app)


@pytest.mark.parametrize(
    "error",
    [ServiceAccountNotFoundException(uuid4()), GroupNotFoundException(uuid4())],
    ids=["account", "group"],
)
def test_given_the_account_or_its_group_gone_after_the_token_check_when_asking_who_it_is_should_answer_the_same_401(
    caplog: pytest.LogCaptureFixture, error: Exception
):
    """A token authenticated just before its group was deleted: the same answer as any refused token."""
    with caplog.at_level(logging.ERROR), _me_client(error) as client:
        response = client.get(f"{BASE}/me")

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid token"}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert "Unexpected error" not in caplog.text
