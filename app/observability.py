"""Logging and request tracing.

Locally logs are readable text; in production (``LOG_FORMAT=json``) each record is one JSON
object per line, which Railway parses into searchable attributes (``@durationMs:>5000``).
Every request gets an ID that appears in all its log lines and in the ``X-Request-ID``
response header.
"""

import json
import logging
import re
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime

from fastapi import Request, Response

#: ID of the request being handled, added to every log record.
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

#: Incoming request IDs are reused only when they look like IDs (no log injection).
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

#: Paths that are not worth a log line per request.
_QUIET_PATHS = ("/health", "/static/", "/favicon.ico")

#: Attributes every LogRecord has; anything else was passed through ``extra``.
#: ``color_message`` is uvicorn's copy of the message with terminal colors.
_RECORD_FIELDS = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {
    "message",
    "color_message",
}

logger = logging.getLogger("app.requests")


def _extra_fields(record: logging.LogRecord) -> dict[str, object]:
    return {key: value for key, value in vars(record).items() if key not in _RECORD_FIELDS}


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ``message``, ``level``, ``logger``, ``time``, extras."""

    _LEVELS = {"WARNING": "warn", "CRITICAL": "error"}

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "message": record.getMessage(),
            "level": self._LEVELS.get(record.levelname, record.levelname.lower()),
            "logger": record.name,
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
        }
        if (request_id := request_id_var.get()) is not None:
            entry["requestId"] = request_id
        entry.update(_extra_fields(record))
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """``LEVEL: logger - message key=value ...`` for reading in a terminal."""

    def __init__(self) -> None:
        super().__init__("%(levelname)s:     %(name)s - %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        fields = _extra_fields(record)
        if (request_id := request_id_var.get()) is not None:
            fields = {"requestId": request_id, **fields}
        if fields:
            line += " " + " ".join(f"{key}={value}" for key, value in fields.items())
        return line


def configure_logging(log_format: str) -> None:
    """Send all logs, including uvicorn's, to stdout in the chosen format."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if log_format == "json" else TextFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)

    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    # The request middleware below replaces uvicorn's access log
    logging.getLogger("uvicorn.access").disabled = True


def _request_id(request: Request) -> str:
    """Reuse the ID set by the edge proxy or the client, or create one."""
    for header in ("x-request-id", "x-railway-request-id"):
        value = request.headers.get(header, "")
        if _SAFE_REQUEST_ID.match(value):
            return value
    return uuid.uuid4().hex[:16]


async def log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Middleware: assign a request ID and log method, path, status and duration."""
    request_id = _request_id(request)
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        if not request.url.path.startswith(_QUIET_PATHS) or status >= 400:
            logger.info(
                "%s %s %s",
                request.method,
                request.url.path,
                status,
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "durationMs": round((time.perf_counter() - started) * 1000, 1),
                },
            )
        request_id_var.reset(token)
