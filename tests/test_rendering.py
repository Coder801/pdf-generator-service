"""End-to-end rendering with real Chromium: page geometry and SSRF protection.

Needs ``playwright install chromium``. The internet is not used: a local server plays
the public site (see ``public_site`` in conftest.py).
"""

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import STATIC_DIR
from app.errors import BlockedAddressError, HostNotFoundError, PageLoadError
from app.pdf_service import generate_pdf_from_html, generate_pdf_from_url
from tests.conftest import SECRET
from tests.helpers import (
    A4_POINTS,
    A5_POINTS,
    LocalSite,
    pdf_page_count,
    pdf_page_size,
    same_size,
)

pytestmark = [pytest.mark.browser, pytest.mark.usefixtures("no_load_delay")]

EXAMPLES = Path(STATIC_DIR) / "examples"


def _url_body(url: str, **extra: object) -> dict:
    return {"currentPage": url, "size": {"width": 1024, "height": 700}, **extra}


# --- HTML mode --------------------------------------------------------------


def test_html_prints_to_a4_portrait() -> None:
    pdf = asyncio.run(generate_pdf_from_html("<h1>Hello</h1>"))

    assert pdf.startswith(b"%PDF-")
    assert pdf_page_count(pdf) == 1
    assert same_size(pdf_page_size(pdf), A4_POINTS)


def test_html_prints_to_a4_landscape() -> None:
    pdf = asyncio.run(generate_pdf_from_html("<h1>Hello</h1>", "landscape"))
    assert same_size(pdf_page_size(pdf), A4_POINTS[::-1])


def test_css_page_size_wins() -> None:
    pdf = asyncio.run(generate_pdf_from_html("<style>@page { size: A5 }</style><h1>A5</h1>"))
    assert same_size(pdf_page_size(pdf), A5_POINTS)


@pytest.mark.parametrize(
    ("example", "orientation", "size"),
    [
        ("invoice", "portrait", A4_POINTS),
        ("report", "portrait", A4_POINTS),
        ("landscape-table", "landscape", A4_POINTS[::-1]),
    ],
)
def test_examples_render(example: str, orientation: str, size: tuple[float, float]) -> None:
    document = (EXAMPLES / f"{example}.html").read_text()
    pdf = asyncio.run(generate_pdf_from_html(document, orientation))

    assert same_size(pdf_page_size(pdf), size)
    if example != "invoice":
        assert pdf_page_count(pdf) >= 2  # multi-page examples really break into pages


def test_html_endpoint_returns_pdf(client: TestClient) -> None:
    response = client.post("/generate-pdf-html", json={"html": "<p>API</p>", "filename": "a"})

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")


def test_html_loads_public_resources(public_site: LocalSite) -> None:
    asyncio.run(generate_pdf_from_html(f'<img src="{public_site.url}/pixel">'))
    assert "/pixel" in public_site.hits


# --- URL mode ---------------------------------------------------------------


def test_url_full_format_matches_viewport_width(public_site: LocalSite) -> None:
    pdf = asyncio.run(generate_pdf_from_url(f"{public_site.url}/", width=1024, height=700))

    width, _ = pdf_page_size(pdf)
    assert pdf_page_count(pdf) == 1
    assert width == pytest.approx(1024 * 0.75, abs=2)  # CSS px to points


@pytest.mark.parametrize(
    ("orientation", "size"), [("portrait", A4_POINTS), ("landscape", A4_POINTS[::-1])]
)
def test_url_a4_format(public_site: LocalSite, orientation: str, size: tuple) -> None:
    pdf = asyncio.run(
        generate_pdf_from_url(f"{public_site.url}/", page_format="a4", orientation=orientation)
    )
    assert same_size(pdf_page_size(pdf), size)


def test_url_endpoint_sends_language(client: TestClient, public_site: LocalSite) -> None:
    response = client.post(
        "/generate-pdf", json=_url_body(f"{public_site.url}/page?x=1", currentLanguage="uk")
    )

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")
    assert "/page?x=1&lang=uk" in public_site.hits


def test_url_unreachable_port(public_ports: set[int]) -> None:
    public_ports.add(9)  # allowed by the policy, but nothing listens there
    with pytest.raises(PageLoadError):
        asyncio.run(generate_pdf_from_url("http://127.0.0.1:9/"))


def test_url_unknown_host() -> None:
    with pytest.raises(HostNotFoundError):
        asyncio.run(generate_pdf_from_url("https://does-not-exist.invalid/"))


# --- SSRF protection --------------------------------------------------------


@pytest.mark.parametrize(
    "make_url",
    [
        lambda port: f"http://127.0.0.1:{port}/",
        lambda port: f"http://localhost:{port}/",
        lambda port: f"http://[::1]:{port}/",
        lambda port: "http://169.254.169.254/latest/meta-data/",
        lambda port: "http://10.0.0.1/",
    ],
    ids=["loopback", "localhost", "ipv6-loopback", "cloud-metadata", "private-network"],
)
def test_internal_url_is_rejected(client: TestClient, internal_site: LocalSite, make_url) -> None:
    response = client.post("/generate-pdf", json=_url_body(make_url(internal_site.port)))

    assert response.status_code == 400
    assert response.json()["code"] == "blocked_address"
    assert internal_site.hits == []


def test_redirect_to_internal_is_rejected(
    client: TestClient, public_site: LocalSite, internal_site: LocalSite
) -> None:
    response = client.post("/generate-pdf", json=_url_body(f"{public_site.url}/redirect"))

    assert response.status_code == 400
    assert response.json()["code"] == "blocked_address"
    assert any(hit.startswith("/redirect") for hit in public_site.hits)
    assert internal_site.hits == []


def test_page_cannot_reach_internal_network(
    client: TestClient, public_site: LocalSite, internal_site: LocalSite
) -> None:
    """Images, iframes, styles, fetch, WebSocket and beacons to the internal site all fail."""
    response = client.post("/generate-pdf", json=_url_body(f"{public_site.url}/attack"))

    assert response.status_code == 200
    assert SECRET.encode() not in response.content
    assert internal_site.hits == []


def test_html_cannot_reach_internal_network(internal_site: LocalSite) -> None:
    document = (
        f'<img src="{internal_site.url}/img">'
        f'<iframe src="{internal_site.url}/iframe"></iframe>'
        '<iframe src="http://169.254.169.254/latest/meta-data/"></iframe>'
        f'<script>fetch("{internal_site.url}/fetch")</script>'
    )
    asyncio.run(generate_pdf_from_html(document))
    assert internal_site.hits == []


def test_direct_call_rejects_internal_url(internal_site: LocalSite) -> None:
    with pytest.raises(BlockedAddressError):
        asyncio.run(generate_pdf_from_url(internal_site.url))
    assert internal_site.hits == []
