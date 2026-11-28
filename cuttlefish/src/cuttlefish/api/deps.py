"""FastAPI dependencies: services, database sessions and the signed-in user."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.api.services import Services
from cuttlefish.db.models import User, UserRole

SESSION_USER_KEY = "user_id"


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


async def get_db(services: ServicesDep) -> AsyncIterator[AsyncSession]:
    assert services.sessions is not None, "the app's lifespan sets the session factory"  # noqa: S101
    async with services.sessions() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]


async def current_user(request: Request, db: DbSession) -> User:
    """The signed-in user, or 401. A session naming a user who no longer exists is cleared."""
    user_id = request.session.get(SESSION_USER_KEY)
    user = await db.get(User, user_id) if isinstance(user_id, int) else None
    if user is None:
        request.session.clear()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


async def owner(user: CurrentUser) -> User:
    if user.role is not UserRole.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can do this")
    return user


Owner = Annotated[User, Depends(owner)]
