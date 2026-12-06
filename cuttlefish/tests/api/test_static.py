"""The API serves the built portal and button.js."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api import create_app
from cuttlefish.api.redaction import Redactor
from cuttlefish.config import Settings
from tests.api.conftest import BASE_URL


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """A stand-in for portal/dist."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Cuttlefish</title>")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log('portal')")
    (tmp_path / "button.js").write_text("console.log('button')")
    (tmp_path.parent / "secret.txt").write_text("outside the dist folder")
    return tmp_path


async def _client(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    redactor: Redactor,
    dist: Path,
) -> AsyncIterator[AsyncClient]:
    settings.portal_dist = dist
    app = create_app(settings, sessions=session_factory, redactor=redactor)
    async with AsyncClient(transport=ASGITransport(app=app), base_url=BASE_URL) as client:
        yield client


@pytest_asyncio.fixture
async def web(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    redactor: Redactor,
    dist: Path,
) -> AsyncIterator[AsyncClient]:
    async for client in _client(settings, session_factory, redactor, dist):
        yield client


async def test_serves_button_js_without_signing_in(web: AsyncClient) -> None:
    response = await web.get("/button.js")
    assert response.status_code == 200
    assert response.text == "console.log('button')"
    assert "javascript" in response.headers["content-type"]
    assert response.headers["cache-control"] == "no-cache"


async def test_serves_hashed_assets_for_good(web: AsyncClient) -> None:
    response = await web.get("/assets/index-abc123.js")
    assert response.status_code == 200
    assert "immutable" in response.headers["cache-control"]


@pytest.mark.parametrize("path", ["/", "/new?page_url=%2Ftasks", "/tickets/12"])
async def test_portal_paths_get_index_html(web: AsyncClient, path: str) -> None:
    response = await web.get(path)
    assert response.status_code == 200
    assert "<title>Cuttlefish</title>" in response.text


@pytest.mark.parametrize("path", ["/api/nonsense", "/auth/nonsense", "/api"])
async def test_unknown_api_paths_are_404_not_the_portal(web: AsyncClient, path: str) -> None:
    response = await web.get(path)
    assert response.status_code == 404
    assert "Cuttlefish</title>" not in response.text


async def test_files_outside_the_dist_folder_are_never_served(web: AsyncClient) -> None:
    for path in ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2F..%2Fsecret.txt"]:
        response = await web.get(path)
        assert "outside the dist folder" not in response.text


async def test_says_when_the_portal_is_not_built(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    redactor: Redactor,
    tmp_path: Path,
) -> None:
    async for client in _client(settings, session_factory, redactor, tmp_path / "missing"):
        response = await client.get("/")
        assert response.status_code == 404
        assert "pnpm build" in response.text
