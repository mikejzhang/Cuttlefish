"""The signed-in user."""

from fastapi import APIRouter
from pydantic import BaseModel

from cuttlefish.api.deps import CurrentUser
from cuttlefish.db.models import UserRole

router = APIRouter(prefix="/api")


class Me(BaseModel):
    id: int
    name: str
    email: str
    role: UserRole


@router.get("/me")
async def get_me(user: CurrentUser) -> Me:
    return Me(id=user.id, name=user.name, email=user.email, role=user.role)
