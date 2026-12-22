"""Sign-in from the target app (target app contract, section 4).

The "Report a bug" button posts a form here, in a new tab, with the app's identity
token and the portal page to open next. A form is used so the token never appears in
a URL, browser history or server logs.
"""

import logging
from html import escape
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from cuttlefish.api.deps import SESSION_USER_KEY, DbSession, ServicesDep
from cuttlefish.api.identity import Identity, InvalidToken, verify_identity_token
from cuttlefish.db.models import User, UserRole

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/auth/token", response_class=Response)
async def sign_in(
    request: Request,
    services: ServicesDep,
    db: DbSession,
    token: Annotated[str, Form()] = "",
    next_path: Annotated[str, Form(alias="next")] = "/",
) -> Response:
    """Check the token, start a session for its user and go to `next`."""
    try:
        identity = verify_identity_token(token, services.identity_key, now=services.clock())
    except InvalidToken as error:
        logger.warning("Refused an identity token: %s", error)
        return _refused(str(error))

    owner_id = services.settings.owner_id
    role = UserRole.OWNER if identity.external_id == owner_id else UserRole.REQUESTER
    user_id = await _save_user(db, identity, role)
    await db.commit()

    request.session.clear()
    request.session[SESSION_USER_KEY] = user_id
    return RedirectResponse(safe_next(next_path), status_code=status.HTTP_303_SEE_OTHER)


async def _save_user(db: DbSession, identity: Identity, role: UserRole) -> int:
    """Create the user, or update their details from the latest token. Safe under races."""
    values = {"name": identity.name, "email": identity.email, "role": role}
    statement = (
        insert(User)
        .values(external_id=identity.external_id, **values)
        .on_conflict_do_update(
            index_elements=[User.external_id], set_={**values, "updated_at": func.now()}
        )
        .returning(User.id)
    )
    user_id = await db.scalar(statement)
    assert user_id is not None  # noqa: S101  (RETURNING always gives the row)
    return user_id


def safe_next(value: str) -> str:
    """`value` if it is a path on this site, otherwise `/`, so sign-in can't redirect away."""
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return "/"
    return value


def _refused(reason: str) -> HTMLResponse:
    page = f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Sign-in failed</title></head>
<body>
<h1>Sign-in failed</h1>
<p>Cuttlefish couldn't check who you are: {escape(reason)}.</p>
<p>Go back to the app and use its "Report a bug" button again.</p>
</body>
</html>
"""
    return HTMLResponse(page, status_code=status.HTTP_401_UNAUTHORIZED)
