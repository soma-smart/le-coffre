from dataclasses import dataclass
from typing import Protocol

from identity_access_management_context.domain.entities import SsoConfiguration


@dataclass(frozen=True)
class SsoUserInfo:
    """
    DTO representing user information returned from SSO provider.
    This is the contract between the gateway and use cases.
    """

    email: str
    display_name: str
    sso_user_id: str
    sso_provider: str
    email_verified: bool | None = None
    """Whether the provider verified the email. None when it did not say."""


@dataclass(frozen=True)
class SsoDiscoveryResult:
    """Result from SSO discovery validation."""

    authorization_endpoint: str
    token_endpoint: str
    userinfo_endpoint: str
    jwks_uri: str | None = None


class SsoGateway(Protocol):
    async def get_authorize_url(self, config: SsoConfiguration, state: str, code_verifier: str, nonce: str) -> str:
        """The provider's login URL, carrying the PKCE challenge of `code_verifier` and the nonce."""
        ...

    async def validate_callback(
        self, config: SsoConfiguration, code: str, code_verifier: str, nonce: str
    ) -> SsoUserInfo:
        """Exchange the code with its PKCE verifier; refuse an ID token without this nonce."""
        ...

    async def publishes_email_verified(self, config: SsoConfiguration) -> bool:
        """Whether the provider lists `email_verified` among the claims it supports."""
        ...

    async def validate_discovery(
        self,
        client_id: str,
        client_secret: str,
        discovery_url: str,
    ) -> SsoDiscoveryResult:
        """
        Validate SSO configuration by checking discovery URL.
        Returns discovery results if valid, raises ValueError if invalid.
        """
        ...
