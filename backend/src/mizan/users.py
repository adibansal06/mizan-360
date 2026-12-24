"""User administration (read-only for now)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from mizan.auth import Principal, require
from mizan.db import Db
from mizan.errors import error_responses
from mizan.models import User
from mizan.policy import Permission, Role

router = APIRouter(prefix="/api/v1/users", tags=["users"])


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    display_name: str
    role: Role
    is_active: bool


@router.get("", responses=error_responses(401, 403))
def list_users(
    db: Db, principal: Annotated[Principal, Depends(require(Permission.MANAGE_USERS))]
) -> list[UserOut]:
    users = db.scalars(select(User).where(User.org_id == principal.org_id).order_by(User.username))
    return [UserOut.model_validate(user) for user in users]
