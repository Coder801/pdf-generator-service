"""Shared fixtures."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

import app.egress as egress
import app.limits as limits
import app.routes as routes
from app.config import settings
from app.limits import RateLimiter, RenderSlots
from main import app
from tests.helpers import LocalSite, html

SECRET = "TOP SECRET internal data"


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with no rate limit and its own browser slots."""
    monkeypatch.setattr(limits, "rate_limiter", RateLimiter(0))
    monkeypatch.setattr(routes, "render_slots", RenderSlots(3, 5))


@pytest.fixture
def client() -> Iterator[TestClient]:
    """API client; one event loop for the whole test, as under uvicorn."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def no_load_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the post-load pause of URL renders to keep tests fast."""
    monkeypatch.setattr(settings, "PAGE_LOAD_DELAY", 0)


@pytest.fixture
def internal_site() -> Iterator[LocalSite]:
    """A service on the internal network that the browser must never reach."""
    site = LocalSite(lambda path: html(f"<h1>{SECRET}</h1>")).start()
    yield site
    site.stop()


@pytest.fixture
def public_ports(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    """Ports on 127.0.0.1 that the address policy treats as public sites.

    Everything else goes through the real policy, so other local ports stay blocked.
    """
    ports: set[int] = set()
    real_resolve = egress.resolve_public

    async def resolve(host: str, port: int) -> list[str]:
        if host in ("127.0.0.1", "localhost") and port in ports:
            return ["127.0.0.1"]
        return await real_resolve(host, port)

    monkeypatch.setattr(egress, "resolve_public", resolve)
    return ports


@pytest.fixture
def public_site(internal_site: LocalSite, public_ports: set[int]) -> Iterator[LocalSite]:
    """A public site controlled by an attacker who wants to reach ``internal_site``.

    - ``/``         — an ordinary page;
    - ``/redirect`` — redirects to the internal site;
    - ``/attack``   — tries every way to make the browser call the internal site;
    - ``/pixel``    — a public resource for HTML documents.
    """
    target = internal_site.url

    def respond(path: str) -> tuple[int, dict[str, str], bytes]:
        if path.startswith("/redirect"):
            return 302, {"Location": f"{target}/secret"}, b""
        if path.startswith("/attack"):
            return html(f"""
                <h1>Attack page</h1>
                <img src="{target}/img">
                <iframe src="http://localhost:{internal_site.port}/iframe"></iframe>
                <link rel="stylesheet" href="{target}/css">
                <script>
                  fetch("{target}/fetch").catch(() => {{}});
                  try {{ new WebSocket("ws://127.0.0.1:{internal_site.port}/ws"); }} catch (e) {{}}
                  navigator.sendBeacon("{target}/beacon", "x");
                </script>""")
        if path.startswith("/pixel"):
            return (
                200,
                {"Content-Type": "image/gif"},
                (
                    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01"
                    b"\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
                ),
            )
        return html("<h1>Public page</h1><p>Hello from a public site.</p>")

    site = LocalSite(respond).start()
    public_ports.add(site.port)
    yield site
    site.stop()
