import pytest

from identity_access_management_context.application.commands import (
    GetSsoAuthorizeUrlCommand,
)
from identity_access_management_context.application.use_cases import (
    GetSsoAuthorizeUrlUseCase,
)
from identity_access_management_context.domain.entities import SsoConfiguration
from identity_access_management_context.domain.exceptions import SsoConfigurationNotFoundError

from ..fakes import (
    FakeSsoConfigurationRepository,
    FakeSsoEncryptionGateway,
    FakeSsoGateway,
)


@pytest.fixture
def use_case(
    sso_gateway: FakeSsoGateway,
    sso_configuration_repository: FakeSsoConfigurationRepository,
    sso_encryption_gateway: FakeSsoEncryptionGateway,
):
    return GetSsoAuthorizeUrlUseCase(sso_gateway, sso_configuration_repository, sso_encryption_gateway)


@pytest.mark.asyncio
async def test_should_return_sso_authorize_url(
    use_case,
    sso_gateway: FakeSsoGateway,
    sso_configuration_repository: FakeSsoConfigurationRepository,
):
    # Arrange
    expected_url = "https://sso.example.com/authorize"
    sso_gateway.set_authorize_url(expected_url)

    sso_configuration_repository.save(
        SsoConfiguration(
            "client_id",
            "encrypted(client_secret)",
            "url",
            "auth",
            "token",
            "userinfo",
            None,
        )
    )

    # Act
    command = GetSsoAuthorizeUrlCommand(state="state", code_verifier="verifier", nonce="nonce")
    result = await use_case.execute(command)

    # Assert
    assert result == expected_url
    assert sso_gateway.last_state == "state"
    assert sso_gateway.last_authorize_binding == ("verifier", "nonce")


@pytest.mark.asyncio
async def test_should_raise_exception_when_no_sso_config(
    use_case: GetSsoAuthorizeUrlUseCase,
):
    # Act & Assert
    command = GetSsoAuthorizeUrlCommand(state="state", code_verifier="verifier", nonce="nonce")
    with pytest.raises(SsoConfigurationNotFoundError):
        await use_case.execute(command)
