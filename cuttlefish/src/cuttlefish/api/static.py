"""Serving the built portal and the button script (ADR-0009).

`pnpm build` in portal/ writes `index.html`, hashed files under `assets/` and
`button.js` into the dist folder (CUTTLEFISH_PORTAL_DIST). Files in it are served as
they are; any other path outside `/api` and `/auth` gets `index.html`, so the portal's
own router can show it.
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse, PlainTextResponse, Response

# Hashed file names change whenever their content does, so they can be kept for good.
LONG_CACHE = "public, max-age=31536000, immutable"
# Everything else, `button.js` included, is checked with the server on each use.
NO_CACHE = "no-cache"

NOT_BUILT = "The portal isn't built. Run `pnpm build` in portal/, or set CUTTLEFISH_PORTAL_DIST."


def portal_router(dist: Path) -> APIRouter:
    """Routes for the built portal. Include it after every other router: it catches all."""
    router = APIRouter(include_in_schema=False)
    root = dist.resolve()

    @router.get("/{path:path}")
    async def portal(path: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        if path.split("/", 1)[0] in {"api", "auth"}:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        if path:
            file = (root / path).resolve()
            if file.is_relative_to(root) and file.is_file():
                cache = LONG_CACHE if file.parent == root / "assets" else NO_CACHE
                return _file(file, cache)
        index = root / "index.html"
        if not index.is_file():
            return PlainTextResponse(NOT_BUILT, status_code=status.HTTP_404_NOT_FOUND)
        return _file(index, NO_CACHE)

    return router


def _file(path: Path, cache: str) -> FileResponse:
    headers = {"Cache-Control": cache, "X-Content-Type-Options": "nosniff"}
    return FileResponse(path, headers=headers)
