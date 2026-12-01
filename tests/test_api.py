"""HTTP API with rendering replaced by fakes: routing, validation, headers, limits, errors."""

import asyncio
import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.limits as limits
import app.routes as routes
from app.config import settings
from app.errors import PageLoadError
from app.limits import RateLimiter, RenderSlots

FAKE_PDF = b"%PDF-1.4 fake"
URL_BODY = {"currentPage": "https://example.com/report", "size": {"width": 1440, "height": 800}}
HTML_BODY = {"html": "<h1>Hello</h1>"}


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple, dict]]:
    """Replace both renderers with fakes that record their arguments."""
    recorded: list[tuple[str, tuple, dict]] = []

    def fake(name: str):
        async def render(*args: Any, **kwargs: Any) -> bytes:
            recorded.append((name, args, kwargs))
            return FAKE_PDF

        return render

    monkeypatch.setattr(routes, "generate_pdf_from_url", fake("url"))
    monkeypatch.setattr(routes, "generate_pdf_from_html", fake("html"))
    return recorded


def _fail_with(monkeypatch: pytest.MonkeyPatch, job) -> None:
    monkeypatch.setattr(routes, "generate_pdf_from_html", job)


# --- pages and docs ---------------------------------------------------------


def test_health(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "PDF Generator", "dev_mode": False}


def test_index_serves_web_interface(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>PDF Generator</title>" in response.text


@pytest.mark.parametrize(
    "path",
    [
        "/static/app.js",
        "/static/styles.css",
        "/static/examples/invoice.html",
        "/static/examples/report.html",
        "/static/examples/landscape-table.html",
    ],
)
def test_static_files(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 200


def test_openapi_lists_api_endpoints_only(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {"/health", "/generate-pdf", "/generate-pdf-html"}


# --- successful requests ----------------------------------------------------


def test_generate_pdf_from_url(client: TestClient, calls: list) -> None:
    body = {**URL_BODY, "currentLanguage": "uk", "format": "a4", "orientation": "landscape"}
    response = client.post("/generate-pdf", json=body)

    assert response.status_code == 200
    assert response.content == FAKE_PDF
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="generated.pdf"'
    assert calls == [
        (
            "url",
            ("https://example.com/report", "uk"),
            {"width": 1440, "height": 800, "page_format": "a4", "orientation": "landscape"},
        )
    ]


def test_generate_pdf_from_url_defaults(client: TestClient, calls: list) -> None:
    client.post("/generate-pdf", json=URL_BODY)
    _, args, kwargs = calls[0]
    assert args[1] == "en"
    assert (kwargs["page_format"], kwargs["orientation"]) == ("full", "portrait")


def test_generate_pdf_from_html(client: TestClient, calls: list) -> None:
    response = client.post("/generate-pdf-html", json={**HTML_BODY, "orientation": "landscape"})

    assert response.status_code == 200
    assert response.content == FAKE_PDF
    assert calls == [("html", ("<h1>Hello</h1>", "landscape"), {})]


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        (None, "attachment; filename=\"document.pdf\"; filename*=UTF-8''document.pdf"),
        ("report", "attachment; filename=\"report.pdf\"; filename*=UTF-8''report.pdf"),
        ("Scan.PDF", "attachment; filename=\"Scan.PDF\"; filename*=UTF-8''Scan.PDF"),
        (
            "Звіт 2026",
            'attachment; filename=" 2026.pdf"; '
            "filename*=UTF-8''%D0%97%D0%B2%D1%96%D1%82%202026.pdf",
        ),
    ],
)
def test_html_download_name(
    client: TestClient, calls: list, filename: str | None, expected: str
) -> None:
    body = HTML_BODY if filename is None else {**HTML_BODY, "filename": filename}
    response = client.post("/generate-pdf-html", json=body)
    assert response.headers["content-disposition"] == expected


# --- validation -------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"currentPage": "not a url"}, "currentPage"),
        ({"currentPage": "ftp://example.com/"}, "currentPage"),
        ({"size": {"width": 100, "height": 800}}, "width"),
        ({"size": {"width": 6000, "height": 800}}, "width"),
        ({"size": {"width": 1440, "height": 100}}, "height"),
        ({"size": {"width": 1440}}, "height"),
        ({"format": "letter"}, "format"),
        ({"orientation": "diagonal"}, "orientation"),
        ({"currentLanguage": "x" * 17}, "currentLanguage"),
    ],
)
def test_url_request_validation(client: TestClient, calls: list, change: dict, field: str) -> None:
    response = client.post("/generate-pdf", json={**URL_BODY, **change})

    assert response.status_code == 422
    assert field in {str(part) for error in response.json()["detail"] for part in error["loc"]}
    assert calls == []


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"html": ""}, "html"),
        ({}, "html"),
        ({**HTML_BODY, "filename": "x" * 201}, "filename"),
        ({**HTML_BODY, "orientation": "upside-down"}, "orientation"),
    ],
)
def test_html_request_validation(client: TestClient, calls: list, body: dict, field: str) -> None:
    response = client.post("/generate-pdf-html", json=body)

    assert response.status_code == 422
    assert field in {str(part) for error in response.json()["detail"] for part in error["loc"]}
    assert calls == []


# --- limits -----------------------------------------------------------------


def test_rate_limit(client: TestClient, calls: list, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "rate_limiter", RateLimiter(2))

    statuses = [client.post("/generate-pdf-html", json=HTML_BODY).status_code for _ in range(2)]
    limited = client.post("/generate-pdf", json=URL_BODY)  # both endpoints share the limit

    assert statuses == [200, 200]
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert 0 < int(limited.headers["retry-after"]) <= 60
    assert len(calls) == 2


def test_rate_limit_per_forwarded_client(
    client: TestClient, calls: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "rate_limiter", RateLimiter(1))
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)

    def post(ip: str) -> int:
        headers = {"X-Forwarded-For": f"spoofed, {ip}"}
        return client.post("/generate-pdf-html", json=HTML_BODY, headers=headers).status_code

    assert [post("203.0.113.1"), post("203.0.113.2"), post("203.0.113.1")] == [200, 200, 429]


def test_busy_when_no_browser_is_free(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes, "render_slots", RenderSlots(1, wait_timeout=0.2))

    async def slow(*args: Any) -> bytes:
        await asyncio.sleep(1)
        return FAKE_PDF

    _fail_with(monkeypatch, slow)
    responses = []

    def post() -> None:
        responses.append(client.post("/generate-pdf-html", json=HTML_BODY))

    threads = [threading.Thread(target=post) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(r.status_code for r in responses) == [200, 503]
    busy = next(r for r in responses if r.status_code == 503)
    assert busy.json()["code"] == "busy"


# --- errors -----------------------------------------------------------------


def test_render_timeout(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "RENDER_TIMEOUT", 0.1)

    async def hang(*args: Any) -> bytes:
        await asyncio.sleep(5)
        return FAKE_PDF

    _fail_with(monkeypatch, hang)
    response = client.post("/generate-pdf-html", json=HTML_BODY)

    assert response.status_code == 504
    assert response.json() == {"detail": "The page took too long to load.", "code": "timeout"}


def test_unexpected_error_hides_details(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: Any) -> bytes:
        raise RuntimeError("password=hunter2 in /etc/app/config.yaml")

    _fail_with(monkeypatch, broken)
    response = client.post("/generate-pdf-html", json=HTML_BODY)

    assert response.status_code == 500
    assert response.json() == {"detail": "Failed to generate PDF.", "code": "render_failed"}
    assert "hunter2" not in response.text


def test_service_errors_pass_through(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def unreachable(*args: Any) -> bytes:
        raise PageLoadError()

    _fail_with(monkeypatch, unreachable)
    response = client.post("/generate-pdf-html", json=HTML_BODY)

    assert response.status_code == 502
    assert response.json()["code"] == "page_load_failed"
