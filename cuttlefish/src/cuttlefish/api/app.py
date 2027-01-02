"""The FastAPI app: the HTTP API for the portal and the target app's sign-in.

    app = create_app()          # settings from the environment
    uvicorn.run(app, ...)       # see __main__.py, the `cuttlefish-api` command

`create_app()` checks the settings it needs and refuses to start without them. Tests
pass in their own settings, session factory, redactor and clock.
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.middleware.sessions import SessionMiddleware

from cuttlefish.api.identity import MIN_KEY_BYTES
from cuttlefish.api.live import TicketListener, conninfo
from cuttlefish.api.redaction import Redactor
from cuttlefish.api.routes import (
    auth,
    controls,
    decisions,
    events,
    me,
    previews,
    request_types,
    tickets,
)
from cuttlefish.api.routes import github as github_routes
from cuttlefish.api.routes.tickets import SubmissionErrors, SubmissionRejected
from cuttlefish.api.services import Services
from cuttlefish.api.static import portal_router
from cuttlefish.config import Settings, get_settings
from cuttlefish.db import create_engine, create_session_factory
from cuttlefish.github.app import GitHubApp, forget_app, register_app
from cuttlefish.github.background import GitHubTasks
from cuttlefish.lifecycle.rules import TransitionNotAllowed
from cuttlefish.request_types import load_request_types

logger = logging.getLogger(__name__)

SESSION_COOKIE = "cuttlefish_session"


class ConfigError(Exception):
    """A setting the API needs is missing or invalid."""


def create_app(
    settings: Settings | None = None,
    *,
    sessions: async_sessionmaker[AsyncSession] | None = None,
    redactor: Redactor | None = None,
    clock: Callable[[], float] = time.time,
    github: GitHubApp | None = None,
    github_tasks: bool = True,
) -> FastAPI:
    """`github` replaces the GitHub App made from the settings (tests give one talking
    to a fake); `github_tasks=False` leaves its background task off."""
    settings = settings or get_settings()
    owns_github = github is None and settings.github_configured
    if owns_github:
        github = GitHubApp(settings)
    services = Services(
        settings=settings,
        identity_key=_identity_key(settings),
        clock=clock,
        request_types=load_request_types(),
        sessions=sessions,
        redactor=redactor,
        github=github,
    )
    session_secret = _session_secret(settings)
    if settings.owner_id is None:
        logger.warning("CUTTLEFISH_OWNER_ID is not set: nobody will have the owner role")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        if services.redactor is None:
            services.redactor = await asyncio.to_thread(Redactor)
        engine = None
        if services.sessions is None:  # otherwise given by the caller, who disposes of it
            engine = create_engine(settings.database_url)
            services.sessions = create_session_factory(engine)
        # Listen on the database the sessions use, which in tests isn't the configured one.
        bind: AsyncEngine = services.sessions.kw["bind"]
        services.listener = TicketListener(conninfo(bind.url))
        await services.listener.start()
        if services.github is not None:
            register_app(services.github)  # so `refresh_mirror()` shares its token
            if github_tasks:
                services.github_tasks = GitHubTasks(services.sessions, services.github)
                services.github_tasks.start()
        try:
            yield
        finally:
            if services.github_tasks is not None:
                await services.github_tasks.stop()
            if services.github is not None:
                forget_app(services.github)
                if owns_github:
                    await services.github.aclose()
            await services.listener.stop()
            if engine is not None:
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
    app.add_exception_handler(SubmissionRejected, _submission_rejected)  # pyright: ignore[reportArgumentType]
    app.add_exception_handler(TransitionNotAllowed, _transition_not_allowed)  # pyright: ignore[reportArgumentType]
    app.include_router(auth.router)
    app.include_router(me.router)
    app.include_router(request_types.router)
    app.include_router(tickets.router)
    app.include_router(events.router)
    app.include_router(controls.router)
    app.include_router(decisions.router)
    app.include_router(previews.router)
    app.include_router(github_routes.router)
    app.include_router(portal_router(settings.portal_dist))  # last: it catches every other path
    return app


async def _submission_rejected(_: Request, error: SubmissionRejected) -> JSONResponse:
    """422 with one error per field, each naming the field, for the form to show inline."""
    body = SubmissionErrors.model_validate({"errors": [vars(e) for e in error.errors]})
    return JSONResponse(body.model_dump(), status_code=status.HTTP_422_UNPROCESSABLE_CONTENT)


async def _transition_not_allowed(_: Request, error: TransitionNotAllowed) -> JSONResponse:
    """409: the lifecycle refused the move, for example a ticket that is already final.
    The message says why."""
    return JSONResponse({"detail": str(error)}, status_code=status.HTTP_409_CONFLICT)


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
