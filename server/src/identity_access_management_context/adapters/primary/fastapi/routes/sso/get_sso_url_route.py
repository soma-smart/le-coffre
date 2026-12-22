import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Response

from config import get_cookie_secure_setting
from identity_access_management_context.adapters.primary.fastapi.app_dependencies import (
    get_sso_url_usecase,
)
from identity_access_management_context.application.commands import GetSsoAuthorizeUrlCommand
from identity_access_management_context.application.use_cases import GetSsoAuthorizeUrlUseCase
from identity_access_management_context.domain.exceptions import (
    IdentityAccessManagementDomainError,
    SsoConfigurationNotFoundError,
    SsoEncryptionUnavailableError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

SSO_STATE_COOKIE = "sso_state"
SSO_CODE_VERIFIER_COOKIE = "sso_code_verifier"
SSO_NONCE_COOKIE = "sso_nonce"
SSO_LOGIN_COOKIES = (SSO_STATE_COOKIE, SSO_CODE_VERIFIER_COOKIE, SSO_NONCE_COOKIE)
SSO_STATE_MAX_AGE_SECONDS = 600


def sso_login_cookie_names() -> tuple[str, str, str]:
    """The state, verifier and nonce cookie names.

    Over https they take the `__Host-` prefix: a browser then accepts them only
    from this exact host, so a sibling subdomain cannot plant its own.
    """
    prefix = "__Host-" if get_cookie_secure_setting() else ""
    state, verifier, nonce = (f"{prefix}{name}" for name in SSO_LOGIN_COOKIES)
    return state, verifier, nonce


@router.get(
    "/sso/url",
    status_code=200,
    summary="Get SSO authorization URL",
    responses={404: {"description": "SSO not configured"}, 503: {"description": "Vault is locked"}},
)
async def get_sso_url(
    response: Response,
    usecase: GetSsoAuthorizeUrlUseCase = Depends(get_sso_url_usecase),
):
    """
    Get the SSO authorization URL.

    Generates a CSRF ``state``, a PKCE ``code_verifier`` and a ``nonce``, each
    bound to the caller via an httpOnly cookie. The URL carries the state, the
    verifier's S256 challenge and the nonce. When the provider calls back, the
    state is checked against its cookie, the verifier goes with the code
    exchange, and the ID token must carry the nonce.
    """
    try:
        command = GetSsoAuthorizeUrlCommand(
            state=secrets.token_urlsafe(32),
            code_verifier=secrets.token_urlsafe(48),
            nonce=secrets.token_urlsafe(32),
        )
        authorize_url = await usecase.execute(command)

        values = (command.state, command.code_verifier, command.nonce)
        for key, value in zip(sso_login_cookie_names(), values, strict=True):
            response.set_cookie(
                key=key,
                value=value,
                httponly=True,
                secure=get_cookie_secure_setting(),
                samesite="lax",  # must survive the top-level GET redirect back from the IdP
                max_age=SSO_STATE_MAX_AGE_SECONDS,
                path="/",  # required by the __Host- prefix
            )

        return authorize_url
    except SsoConfigurationNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except SsoEncryptionUnavailableError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except IdentityAccessManagementDomainError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error in get SSO URL")
        raise HTTPException(status_code=500, detail="Internal server error") from e
