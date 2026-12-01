"""Structured logs, request IDs and the render log record."""

import json
import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.routes as routes
from app.observability import JsonFormatter, TextFormatter, request_id_var


def _record(message: str = "hello", level: int = logging.INFO, **extra: Any) -> logging.LogRecord:
    record = logging.LogRecord("app.test", level, __file__, 1, message, (), None)
    record.__dict__.update(extra)
    return record


def test_json_formatter_writes_one_line_with_railway_fields() -> None:
    line = JsonFormatter().format(_record(level=logging.WARNING, durationMs=12.5, mode="html"))
    entry = json.loads(line)

    assert "\n" not in line
    assert entry["message"] == "hello"
    assert entry["level"] == "warn"  # Railway's name for warnings
    assert entry["logger"] == "app.test"
    assert entry["durationMs"] == 12.5
    assert entry["mode"] == "html"
    assert entry["time"].endswith("+00:00")


def test_json_formatter_keeps_traceback_on_one_line() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = _record(level=logging.ERROR)
        record.exc_info = __import__("sys").exc_info()

    line = JsonFormatter().format(record)

    assert "\n" not in line
    assert "ValueError: boom" in json.loads(line)["exception"]


def test_formatters_add_request_id() -> None:
    token = request_id_var.set("req-42")
    try:
        assert json.loads(JsonFormatter().format(_record()))["requestId"] == "req-42"
        assert "requestId=req-42" in TextFormatter().format(_record())
    finally:
        request_id_var.reset(token)


def test_uvicorn_color_message_is_dropped() -> None:
    entry = json.loads(JsonFormatter().format(_record(color_message="\x1b[36mhello\x1b[0m")))
    assert "color_message" not in entry


def test_text_formatter_appends_fields() -> None:
    line = TextFormatter().format(_record(status=200, path="/x"))
    assert line.endswith("hello status=200 path=/x")


def test_response_has_request_id(client: TestClient) -> None:
    generated = client.get("/").headers["x-request-id"]
    reused = client.get("/", headers={"X-Request-ID": "abc-123"}).headers["x-request-id"]
    from_railway = client.get("/", headers={"X-Railway-Request-Id": "rw_1"}).headers["x-request-id"]
    unsafe = client.get("/", headers={"X-Request-ID": "bad id\nforged"}).headers["x-request-id"]

    assert len(generated) == 16
    assert reused == "abc-123"
    assert from_railway == "rw_1"
    assert unsafe not in ("bad id\nforged", "") and "\n" not in unsafe


def test_requests_are_logged(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.requests")
    client.get("/")
    client.get("/health")  # health checks are not logged
    client.get("/missing")

    records = [r for r in caplog.records if r.name == "app.requests"]

    assert [(r.method, r.path, r.status) for r in records] == [
        ("GET", "/", 200),
        ("GET", "/missing", 404),
    ]
    assert all(r.durationMs >= 0 for r in records)


@pytest.fixture
def render_log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.INFO, logger="app.routes")
    return caplog


def _render_record(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
    return next(r for r in caplog.records if r.getMessage().startswith("pdf render"))


def test_successful_render_is_logged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, render_log: pytest.LogCaptureFixture
) -> None:
    async def fake(*args: Any) -> bytes:
        return b"%PDF-12345"

    monkeypatch.setattr(routes, "generate_pdf_from_html", fake)
    client.post("/generate-pdf-html", json={"html": "<p>secret document</p>"})

    record = _render_record(render_log)
    assert (record.mode, record.outcome, record.pdfBytes, record.htmlBytes) == (
        "html",
        "ok",
        10,
        22,
    )
    assert record.queueMs >= 0 and record.renderMs >= 0
    assert "secret document" not in json.dumps(record.__dict__, default=str)


def test_failed_render_is_logged_with_code(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, render_log: pytest.LogCaptureFixture
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> bytes:
        raise RuntimeError("boom")

    monkeypatch.setattr(routes, "generate_pdf_from_url", fake)
    body = {
        "currentPage": "https://example.com/a?token=s3cr3t",
        "size": {"width": 800, "height": 600},
    }
    client.post("/generate-pdf", json=body)

    record = _render_record(render_log)
    assert record.levelno == logging.WARNING
    assert (record.mode, record.host, record.outcome) == ("url", "example.com", "render_failed")
    assert "s3cr3t" not in json.dumps(record.__dict__, default=str)
