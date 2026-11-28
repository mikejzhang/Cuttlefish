"""The FastAPI app: the HTTP API for the portal and the target app's sign-in.

    app = create_app()          # settings from the environment
    uvicorn.run(app, ...)       # see __main__.py, the `cuttlefish-api` command

`create_app()` checks the settings it needs and refuses to start without them. Tests
pass in their own settings, session factory and clock.
"""

import logging
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.middleware.sessions import SessionMiddleware

from cuttlefish.api.identity import MIN_KEY_BYTES
from cuttlefish.api.routes import auth, me
from cuttlefish.api.services import Services
from cuttlefish.config import Settings, get_settings
from cuttlefish.db import create_engine, create_session_factory

logger = logging.getLogger(__name__)

SESSION_COOKIE = "cuttlefish_session"


class ConfigError(Exception):
    """A setting the API needs is missing or invalid."""


def create_app(
    settings: Settings | None = None,
    *,
    sessions: async_sessionmaker[AsyncSession] | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    settings = settings or get_settings()
    services = Services(
        settings=settings,
        identity_key=_identity_key(settings),
        clock=clock,
        sessions=sessions,
    )
    session_secret = _session_secret(settings)
    if settings.owner_id is None:
        logger.warning("CUTTLEFISH_OWNER_ID is not set: nobody will have the owner role")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        if services.sessions is not None:  # given by the caller, which also disposes of it
            yield
            return
        engine = create_engine(settings.database_url)
        services.sessions = create_session_factory(engine)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Cuttlefish", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
    app.state.services = services
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        session_cookie=SESSION_COOKIE,
        max_age=settings.session_max_age_s,
        same_site="lax",
        https_only=settings.cookie_secure,
    )
    app.include_router(auth.router)
    app.include_router(me.router)
    return app


def _identity_key(settings: Settings) -> bytes:
    if settings.identity_key is None:
        raise ConfigError("Set CUTTLEFISH_IDENTITY_KEY, the key shared with the target app")
    key = settings.identity_key.get_secret_value().encode()
    if len(key) < MIN_KEY_BYTES:
        raise ConfigError(f"CUTTLEFISH_IDENTITY_KEY must be at least {MIN_KEY_BYTES} bytes")
    return key


def _session_secret(settings: Settings) -> str:
    if settings.session_secret is None:
        raise ConfigError("Set CUTTLEFISH_SESSION_SECRET, which signs the session cookie")
    secret = settings.session_secret.get_secret_value()
    if len(secret.encode()) < MIN_KEY_BYTES:
        raise ConfigError(f"CUTTLEFISH_SESSION_SECRET must be at least {MIN_KEY_BYTES} bytes")
    return secret
