import logging
from datetime import datetime
from enum import Enum
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from password_management_context.adapters.primary.fastapi.app_dependencies import (
    get_list_resource_access_usecase,
)
from password_management_context.application.commands import ListAccessCommand
from password_management_context.application.use_cases import ListAccessUseCase
from password_management_context.domain.exceptions import (
    PasswordAccessDeniedError,
    PasswordNotFoundError,
)
from shared_kernel.adapters.primary.dependencies import get_current_user
from shared_kernel.domain.entities import ValidatedUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/passwords", tags=["Password Management"])


class PermissionEnum(str, Enum):
    READ = "read"


class AccessRoleEnum(str, Enum):
    OWNER = "owner"
    MEMBER = "member"


class UserAccessItem(BaseModel):
    """A single access link: a user reaches the password through one group."""

    user_id: UUID
    group_id: UUID
    role_in_group: AccessRoleEnum
    group_role: AccessRoleEnum
    permissions: list[PermissionEnum]
    expires_at: datetime | None = None


class GroupAccessItem(BaseModel):
    group_id: UUID
    role: AccessRoleEnum
    permissions: list[PermissionEnum]
    expires_at: datetime | None = None


class ListPasswordAccessResponse(BaseModel):
    resource_id: UUID
    user_access_list: list[UserAccessItem]
    group_access_list: list[GroupAccessItem]


@router.get(
    "/{password_id}/access",
    response_model=ListPasswordAccessResponse,
    status_code=200,
    summary="List all users who have access to a password",
)
def list_password_access(
    password_id: UUID,
    current_user: ValidatedUser = Depends(get_current_user),
    usecase: ListAccessUseCase = Depends(get_list_resource_access_usecase),
):
    """
    List all users who have access to a specific password.

    - **password_id**: UUID of the password to query access for
    - **Authentication**: Requires authentication via access_token cookie

    Returns a list of users with their permissions and ownership status.
    Only someone who can read the password gets an answer. The owner group, and
    administrators who can read the password, see every access. A group the
    password is shared with sees the owners of the owner group and its own
    groups, not the other shares.

    Shares that have already expired are still listed, carrying a past
    **expires_at**, so their owner can see them and extend them.
    """
    try:
        command = ListAccessCommand(
            requesting_user=current_user.to_authenticated_user(),
            password_id=password_id,
        )
        result = usecase.execute(command)

        ret = ListPasswordAccessResponse(resource_id=password_id, user_access_list=[], group_access_list=[])
        for user_access in result.user_accesses:
            ret.user_access_list.append(
                UserAccessItem(
                    user_id=user_access.principal_id,
                    group_id=user_access.group_id,
                    role_in_group=AccessRoleEnum(user_access.role_in_group.value),
                    group_role=AccessRoleEnum(user_access.group_role.value),
                    permissions=[PermissionEnum(perm.value) for perm in user_access.permissions],
                    expires_at=user_access.expires_at,
                )
            )
        for group_access in result.group_accesses:
            ret.group_access_list.append(
                GroupAccessItem(
                    group_id=group_access.group_id,
                    role=AccessRoleEnum(group_access.role.value),
                    permissions=[PermissionEnum(perm.value) for perm in group_access.permissions],
                    expires_at=group_access.expires_at,
                )
            )
        return ret
    except PasswordAccessDeniedError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except PasswordNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error in list password access")
        raise HTTPException(status_code=500, detail="Internal server error") from e
