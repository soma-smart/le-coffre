import logging
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from authlib.integrations.httpx_client import AsyncOAuth2Client

from identity_access_management_context.adapters.secondary.sso_url_validator import (
    SsoUrlValidator,
)
from identity_access_management_context.application.gateways import (
    SsoDiscoveryResult,
    SsoGateway,
    SsoUserInfo,
)
from identity_access_management_context.domain.entities import SsoConfiguration
from identity_access_management_context.domain.exceptions import (
    InvalidSsoCodeException,
    InvalidSsoSettingsException,
)

logger = logging.getLogger(__name__)

_HTTP_TIMEOUT_SECONDS = 10.0
_ID_TOKEN_CLOCK_SKEW_SECONDS = 60


class OAuth2SsoGateway(SsoGateway):
    """
    SSO Gateway implementation using OAuth2/OIDC protocol.

    Reads configuration from repository and uses encryption service for secrets.
    """

    def __init__(
        self,
        redirect_uri: str,
        scope: str = "openid email profile",
        provider: str = "default",
        url_validator: SsoUrlValidator | None = None,
    ):
        self.redirect_uri = redirect_uri
        self.scope = scope
        self.provider = provider
        self._url_validator = url_validator or SsoUrlValidator()

    async def validate_discovery(
        self,
        client_id: str,
        client_secret: str,
        discovery_url: str,
    ) -> SsoDiscoveryResult:
        """Validate SSO discovery configuration and return endpoints."""
        self._url_validator.validate(discovery_url)

        try:
            async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS, follow_redirects=False) as client:
                response = await client.get(discovery_url)
                response.raise_for_status()
                config = response.json()
        except InvalidSsoSettingsException:
            raise
        except Exception as e:
            logger.warning("SSO discovery request failed for %s: %s", discovery_url, e)
            raise InvalidSsoSettingsException("Unable to retrieve the SSO discovery document") from e

        required_fields = ["authorization_endpoint", "token_endpoint", "userinfo_endpoint"]
        missing_fields = [field for field in required_fields if not config.get(field)]
        if missing_fields:
            raise InvalidSsoSettingsException(
                f"The SSO discovery document is missing required fields: {missing_fields}"
            )

        discovery_result = SsoDiscoveryResult(
            authorization_endpoint=config["authorization_endpoint"],
            token_endpoint=config["token_endpoint"],
            userinfo_endpoint=config["userinfo_endpoint"],
            jwks_uri=config.get("jwks_uri"),
        )

        for endpoint in (
            discovery_result.authorization_endpoint,
            discovery_result.token_endpoint,
            discovery_result.userinfo_endpoint,
            discovery_result.jwks_uri,
        ):
            if endpoint:
                self._url_validator.validate(endpoint)

        return discovery_result

    def _get_oauth_client(self, config: SsoConfiguration) -> AsyncOAuth2Client:
        """Get or create the OAuth2 client from stored configuration."""
        # Decrypt the client secret before using it
        return AsyncOAuth2Client(
            client_id=config.client_id,
            client_secret=config.client_secret_decrypted,
            scope=self.scope,
            redirect_uri=self.redirect_uri,
            timeout=_HTTP_TIMEOUT_SECONDS,
            follow_redirects=False,
            code_challenge_method="S256",
        )

    async def get_authorize_url(self, config: SsoConfiguration, state: str, code_verifier: str, nonce: str) -> str:
        """Generate OAuth2 authorization URL."""
        # Defense in depth: never hand a non-https authorization endpoint to the
        # client. A `javascript:`/`data:` value (e.g. from a config persisted before
        # discovery-time validation existed) would be a stored XSS once the browser
        # assigns it to window.location. Only the scheme matters here (the server
        # never connects to this endpoint), so skip the DNS/SSRF checks.
        self._url_validator.validate_scheme(config.authorization_endpoint)

        client = self._get_oauth_client(config)

        # The state, PKCE verifier and nonce come from the caller, which binds them to the browser.
        authorization_url, _ = client.create_authorization_url(
            config.authorization_endpoint,
            state=state,
            code_verifier=code_verifier,
            nonce=nonce,
        )

        return authorization_url

    async def validate_callback(
        self, config: SsoConfiguration, code: str, code_verifier: str, nonce: str
    ) -> SsoUserInfo:
        """
        Validate OAuth2 authorization code and return user information.

        This method:
        1. Exchanges the authorization code for access token
        2. Fetches user information from the provider
        3. Returns a standardized SsoUserInfo object (provider data only)

        Args:
            config: SSO configuration with client credentials and endpoints
            code: The authorization code from the SSO provider
            code_verifier: The PKCE verifier of the browser that started the login
            nonce: The nonce of that browser, which the ID token must carry

        The redirect URI is always the server's own: SSO only ever signs in a
        browser. Non-browser clients pair through the device flow instead.
        """

        # Re-validate persisted endpoints before any outbound call (defense in depth:
        # configs stored before this guard existed, or DNS rebinding, must not reach internal hosts).
        self._url_validator.validate(config.token_endpoint)
        self._url_validator.validate(config.userinfo_endpoint)

        client = self._get_oauth_client(config)

        try:
            # Exchange authorization code for access token
            auth_response = f"{self.redirect_uri}?{urlencode({'code': code})}"

            token = await client.fetch_token(
                config.token_endpoint,
                authorization_response=auth_response,
                code_verifier=code_verifier,
            )
            subject = self._check_id_token(token, config.client_id, nonce)

            # Fetch user information
            async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS, follow_redirects=False) as http_client:
                # Set the token for authorized requests
                client.token = token

                # Use the client's session to make authenticated requests
                headers = {"Authorization": f"Bearer {token['access_token']}"}
                resp = await http_client.get(config.userinfo_endpoint, headers=headers)
                resp.raise_for_status()
                user_info = resp.json()
            # The nonce vouches for the ID token only: the user info must describe the same person.
            if str(user_info.get("sub") or "") != subject:
                raise InvalidSsoCodeException("The user info does not describe the subject of the ID token")

            # Extract user information based on provider
            email = self._extract_email(user_info)
            display_name = self._extract_display_name(user_info)
            sso_user_id = self._extract_user_id(user_info)

            return SsoUserInfo(
                email=email,
                display_name=display_name,
                sso_user_id=sso_user_id,
                sso_provider=self.provider,
                email_verified=self._extract_email_verified(user_info),
            )

        except InvalidSsoCodeException as e:
            logger.warning("SSO callback refused: %s", e)
            raise
        except Exception as e:
            logger.warning("SSO callback validation failed: %s", e)
            raise InvalidSsoCodeException("SSO authentication failed") from e

    @staticmethod
    def _check_id_token(token: dict[str, Any], client_id: str, nonce: str) -> str:
        """The ID token's subject. Refuse a token issued to another client, not valid now, or for another login."""
        id_token = token.get("id_token")
        if not id_token:
            raise InvalidSsoCodeException("The SSO provider returned no ID token")
        # Received straight from the token endpoint over TLS: OIDC Core 3.1.3.7 lets TLS stand for the signature.
        try:
            claims = jwt.decode(
                id_token,
                options={"verify_signature": False, "verify_exp": True, "verify_nbf": True, "require": ["exp", "sub"]},
                leeway=_ID_TOKEN_CLOCK_SKEW_SECONDS,
            )
        except jwt.PyJWTError as e:
            raise InvalidSsoCodeException(f"The ID token is not usable: {e}") from e
        if not claims["sub"]:
            raise InvalidSsoCodeException("The ID token names no subject")
        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        if client_id not in audiences:
            raise InvalidSsoCodeException("The ID token was issued to another client")
        if claims.get("azp", client_id) != client_id:
            raise InvalidSsoCodeException("The ID token was authorized for another client")
        if not secrets.compare_digest(str(claims.get("nonce") or "").encode(), nonce.encode()):
            raise InvalidSsoCodeException("The ID token does not carry the nonce of this login")
        return str(claims["sub"])

    async def publishes_email_verified(self, config: SsoConfiguration) -> bool:
        """Whether the provider's discovery document lists `email_verified` among its claims."""
        self._url_validator.validate(config.discovery_url)
        try:
            async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS, follow_redirects=False) as client:
                response = await client.get(config.discovery_url)
                response.raise_for_status()
                claims_supported = response.json().get("claims_supported") or []
        except Exception as e:
            logger.warning("SSO discovery request failed for %s: %s", config.discovery_url, e)
            raise InvalidSsoCodeException("SSO authentication failed") from e
        return "email_verified" in claims_supported

    @staticmethod
    def _extract_email_verified(user_info: dict[str, Any]) -> bool | None:
        """None when the provider did not say. Some send the claim as text.

        It vouches for the `email` claim only, not for the `mail` or `userPrincipalName` fallbacks.
        """
        if "email_verified" not in user_info or not user_info.get("email"):
            return None
        value = user_info["email_verified"]
        return value is True or (isinstance(value, str) and value.lower() == "true")

    def _extract_email(self, user_info: dict[str, Any]) -> str:
        """Extract email from user info based on provider."""
        # Common email fields across providers
        email_fields = ["email", "mail", "userPrincipalName"]

        for field in email_fields:
            if field in user_info and user_info[field]:
                return user_info[field]

        raise InvalidSsoCodeException("Email not found in user information")

    def _extract_display_name(self, user_info: dict[str, Any]) -> str:
        """Extract display name from user info based on provider."""
        # Try different name fields
        if "name" in user_info and user_info["name"]:
            return user_info["name"]

        if "displayName" in user_info and user_info["displayName"]:
            return user_info["displayName"]

        # Fallback: construct from first/last name
        first_name = user_info.get("given_name", user_info.get("givenName", ""))
        last_name = user_info.get("family_name", user_info.get("surname", ""))

        if first_name or last_name:
            return f"{first_name} {last_name}".strip()

        # Ultimate fallback: use email
        return self._extract_email(user_info)

    def _extract_user_id(self, user_info: dict[str, Any]) -> str:
        """Extract unique user ID from user info based on provider."""
        # Common ID fields across providers
        id_fields = ["sub", "id", "oid", "objectId"]

        for field in id_fields:
            if field in user_info and user_info[field]:
                return str(user_info[field])

        raise InvalidSsoCodeException("User ID not found in user information")
