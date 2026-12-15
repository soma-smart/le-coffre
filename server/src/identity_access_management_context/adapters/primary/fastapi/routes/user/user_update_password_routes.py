import logging

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from config import (
    get_cookie_secure_setting,
    get_jwt_access_token_expiration_seconds,
    get_jwt_refresh_token_expiration_seconds,
)
from identity_access_management_context.adapters.primary.fastapi.app_dependencies import (
    get_client_ip,
    get_update_user_password_usecase,
)
from identity_access_management_context.application.commands import (
    UpdateUserPasswordCommand,
)
from identity_access_management_context.application.use_cases import (
    UpdateUserPasswordUseCase,
)
from identity_access_management_context.domain.exceptions import (
    AccountLockedException,
    IdentityAccessManagementDomainError,
    InvalidCredentialsException,
    UserNotFoundException,
)
from shared_kernel.adapters.primary.dependencies import get_current_user
from shared_kernel.domain.entities import ValidatedUser

router = APIRouter(prefix="/users", tags=["User Management"])


class UpdateUserPasswordRequest(BaseModel):
    old_password: str
    new_password: str


@router.put(
    "/me/password",
    status_code=204,
    summary="Update current user's password",
)
def update_user_password(
    request: UpdateUserPasswordRequest,
    response: Response,
    current_user: ValidatedUser = Depends(get_current_user),
    usecase: UpdateUserPasswordUseCase = Depends(get_update_user_password_usecase),
    client_ip: str = Depends(get_client_ip),
):
    """
    Update the authenticated user's password.

    - **old_password**: Current password for verification
    - **new_password**: New password to set
    - **Authentication**: Requires authentication via access_token cookie

    Returns status code 204 (No Content) on successful password update.

    Raises:
    - 400: If old password is incorrect. Not 401: the session is valid, and a 401 would
      make the client refresh it and send the same guess again
    - 429: Too many attempts at the current password; Retry-After gives the wait in seconds
    - 404: If user not found
    """
    try:
        command = UpdateUserPasswordCommand(
            user_id=current_user.user_id,
            old_password=request.old_password,
            new_password=request.new_password,
            client_ip=client_ip,
        )
        result = usecase.execute(command)

        is_secure = get_cookie_secure_setting()
        response.set_cookie(
            key="access_token",
            value=result.access_token,
            httponly=True,
            secure=is_secure,
            samesite="strict",
            max_age=get_jwt_access_token_expiration_seconds(),
        )
        response.set_cookie(
            key="refresh_token",
            value=result.refresh_token,
            httponly=True,
            secure=is_secure,
            samesite="strict",
            max_age=get_jwt_refresh_token_expiration_seconds(),
        )
        response.set_cookie(
            key="logged_in",
            value="true",
            httponly=False,
            secure=is_secure,
            samesite="strict",
            max_age=get_jwt_access_token_expiration_seconds(),
        )

    except AccountLockedException as e:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts",
            headers={"Retry-After": str(e.retry_after_seconds)},
        ) from e
    except InvalidCredentialsException as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except UserNotFoundException as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except IdentityAccessManagementDomainError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logging.error(e)
        raise HTTPException(status_code=500, detail="Internal server error") from e
