import logging
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from config import (
    get_cookie_secure_setting,
    get_jwt_access_token_expiration_seconds,
    get_jwt_refresh_token_expiration_seconds,
)
from identity_access_management_context.adapters.primary.fastapi.app_dependencies import (
    get_sso_login_usecase,
)
from identity_access_management_context.adapters.primary.fastapi.routes.sso.get_sso_url_route import (
    sso_login_cookie_names,
)
from identity_access_management_context.application.commands.sso_login_command import (
    SsoLoginCommand,
)
from identity_access_management_context.application.use_cases import SsoLoginUseCase
from identity_access_management_context.domain.exceptions import (
    EmailAlreadyUsedException,
    IdentityAccessManagementDomainError,
    InvalidSsoCodeException,
    SsoEmailNotVerifiedException,
    SsoEncryptionUnavailableError,
)
from shared_kernel.adapters.primary.cookie_revocation import revoke_cookie

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

REDIRECT_URI_OVERRIDE_PARAM = "redirect_uri"
REDIRECT_URI_OVERRIDE_DETAIL = (
    "The redirect_uri override is no longer supported. "
    "Non-browser clients must pair through /extension/device/register."
)


def _revoke_sso_state(request: Request, response: Response) -> None:
    for key in sso_login_cookie_names():
        revoke_cookie(request, response, key, secure=get_cookie_secure_setting(), samesite="lax")


def _state_rejection_reason(request: Request, state: str | None) -> str | None:
    """Why the CSRF state check failed, or None when it passed."""
    if not state:
        return "state query parameter missing"
    for key in sso_login_cookie_names():
        if not request.cookies.get(key):
            return f"{key} cookie missing: the client must reuse one cookie jar across /auth/sso/url and this callback"
    state_cookie, _, _ = sso_login_cookie_names()
    if not secrets.compare_digest(state.encode(), request.cookies[state_cookie].encode()):
        return "state mismatch"
    return None


class SsoUserInfo(BaseModel):
    user_id: UUID
    email: str
    display_name: str
    is_new_user: bool


class SsoCallbackResponse(BaseModel):
    message: str
    user: SsoUserInfo


@router.get(
    "/sso/callback",
    status_code=200,
    response_model=SsoCallbackResponse,
    summary="SSO callback endpoint",
    responses={503: {"description": "Vault is locked"}},
)
async def sso_callback(
    request: Request,
    response: Response,
    code: str = Query(..., description="Authorization code from SSO provider"),
    state: str = Query(None, description="State parameter for CSRF protection"),
    usecase: SsoLoginUseCase = Depends(get_sso_login_usecase),
):
    """
    SSO callback endpoint.

    This endpoint is called by the SSO provider after the user has authorized the application.
    It exchanges the authorization code for an access token and signs the user in.

    - **code**: The authorization code provided by the SSO provider
    - **state**: (Optional) State parameter for CSRF protection

    Returns user information and sets HTTP-only secure cookies with JWT tokens.

    The state must match the cookie set by `/auth/sso/url`; the PKCE verifier and
    nonce cookies set there go with the code exchange, and the ID token must carry
    that nonce. Otherwise the answer is 400.

    A first login creates the account, and answers 403 when the provider has not
    verified the email: false, or absent at a provider that lists the claim.

    Browser only: the provider always redirects to the vault's own callback page.
    Non-browser clients (CLI, scripts) pair through `/extension/device/register`.
    """
    if REDIRECT_URI_OVERRIDE_PARAM in request.query_params:
        # This override let a CLI catch the code on a loopback listener and walk
        # away with a full web session. Refused loudly rather than ignored, so a
        # client still sending it learns where to go instead of seeing an
        # opaque `invalid_grant` from the provider.
        logger.warning("Rejecting SSO callback: redirect_uri override is no longer supported")
        _revoke_sso_state(request, response)
        raise HTTPException(status_code=400, detail=REDIRECT_URI_OVERRIDE_DETAIL)

    rejection_reason = _state_rejection_reason(request, state)
    if rejection_reason:
        # The body stays generic so a forged state learns nothing. The reason goes
        # to the log only, and never carries the state itself — it is a CSRF token.
        logger.warning("Rejecting SSO callback: %s", rejection_reason)
        _revoke_sso_state(request, response)
        raise HTTPException(status_code=400, detail="Invalid SSO state")
    # The state is single-use: revoke it now, so it stays revoked even when the
    # code exchange below fails and the route raises.
    _revoke_sso_state(request, response)

    try:
        _, verifier_cookie, nonce_cookie = sso_login_cookie_names()
        command = SsoLoginCommand(
            code=code,
            code_verifier=request.cookies[verifier_cookie],
            nonce=request.cookies[nonce_cookie],
        )
        result = await usecase.execute(command)

        # Set JWT tokens in HTTP-only cookies (not accessible by JavaScript)
        is_secure = get_cookie_secure_setting()

        response.set_cookie(
            key="access_token",
            value=result.jwt_token,
            httponly=True,
            secure=is_secure,  # HTTPS only in production
            samesite="strict",  # CSRF protection
            max_age=get_jwt_access_token_expiration_seconds(),
        )

        response.set_cookie(
            key="refresh_token",
            value=result.refresh_token,
            httponly=True,
            secure=is_secure,  # HTTPS only in production
            samesite="strict",
            max_age=get_jwt_refresh_token_expiration_seconds(),
        )

        # Set a non-httpOnly cookie that frontend can read to check auth status
        response.set_cookie(
            key="logged_in",
            value="true",
            httponly=False,  # JavaScript can read this
            secure=is_secure,
            samesite="strict",
            max_age=get_jwt_access_token_expiration_seconds(),
        )

        return SsoCallbackResponse(
            message="SSO authentication successful",
            user=SsoUserInfo(
                user_id=result.user_id,
                email=result.email,
                display_name=result.display_name,
                is_new_user=result.is_new_user,
            ),
        )
    except InvalidSsoCodeException as e:
        raise HTTPException(status_code=400, detail="SSO authentication failed") from e
    except SsoEmailNotVerifiedException as e:
        raise HTTPException(
            status_code=403, detail=f"{e}. Verify it with the provider, or ask an administrator."
        ) from e
    except EmailAlreadyUsedException as e:
        raise HTTPException(status_code=409, detail=f"{e}. Ask an administrator.") from e
    except SsoEncryptionUnavailableError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except IdentityAccessManagementDomainError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error in SSO callback")
        raise HTTPException(status_code=500, detail="Internal server error") from e
