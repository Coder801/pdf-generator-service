"""HTTP endpoints of the service."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response

from app.config import STATIC_DIR, settings
from app.errors import RenderTimeoutError, ServiceError
from app.limits import rate_limit, render_slots
from app.models import ErrorResponse, HealthCheckResponse, PDFHtmlRequest, PDFRequest
from app.pdf_service import generate_pdf_from_html, generate_pdf_from_url

PDF_MEDIA_TYPE = "application/pdf"

logger = logging.getLogger(__name__)

router = APIRouter()

#: OpenAPI description of the responses shared by the PDF endpoints.
PDF_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"content": {PDF_MEDIA_TYPE: {}}, "description": "The generated PDF file."},
    400: {"model": ErrorResponse, "description": "Blocked or unknown address."},
    429: {"model": ErrorResponse, "description": "Too many requests from this client."},
    500: {"model": ErrorResponse, "description": "Unexpected rendering failure."},
    502: {"model": ErrorResponse, "description": "The page could not be loaded."},
    503: {"model": ErrorResponse, "description": "All browsers are busy."},
    504: {"model": ErrorResponse, "description": "The page took too long to load."},
}


def _content_disposition(filename: str) -> str:
    """Build an ``attachment`` header value that supports non-ASCII file names (RFC 6266)."""
    name = filename if filename.lower().endswith(".pdf") else f"{filename}.pdf"
    ascii_name = name.encode("ascii", "ignore").decode() or "document.pdf"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


async def _render(job: Callable[[], Awaitable[bytes]], **fields: object) -> bytes:
    """Run a rendering job within the concurrency limit and the overall timeout.

    Logs one ``pdf render`` record with the outcome, the time spent waiting for a browser
    and rendering, the PDF size and ``fields`` (never the document or the full URL).
    Unexpected exceptions are logged and replaced by a generic error, so internal
    details never reach the client.
    """
    queued = time.perf_counter()
    outcome = "ok"
    pdf = b""
    render_started: float | None = None
    try:
        async with render_slots.acquire():
            render_started = time.perf_counter()
            try:
                pdf = await asyncio.wait_for(job(), timeout=settings.RENDER_TIMEOUT)
                return pdf
            except ServiceError:
                raise
            except TimeoutError as error:
                raise RenderTimeoutError() from error
            except Exception as error:
                logger.exception("PDF generation failed")
                raise ServiceError() from error
    except ServiceError as error:
        outcome = error.code
        raise
    finally:
        finished = time.perf_counter()
        waited = (render_started or finished) - queued
        rendered = finished - render_started if render_started is not None else 0.0
        logger.log(
            logging.INFO if outcome == "ok" else logging.WARNING,
            "pdf render %s",
            outcome,
            extra={
                **fields,
                "outcome": outcome,
                "queueMs": round(waited * 1000, 1),
                "renderMs": round(rendered * 1000, 1),
                "pdfBytes": len(pdf),
            },
        )


@router.get("/", include_in_schema=False)
async def index() -> FileResponse:
    """Demo web interface."""
    return FileResponse(STATIC_DIR / "index.html")


@router.get("/health", response_model=HealthCheckResponse, tags=["health"])
async def health_check() -> HealthCheckResponse:
    """Health check endpoint."""
    return HealthCheckResponse(
        status="ok",
        service="PDF Generator",
        dev_mode=settings.DEV_MODE,
    )


@router.post(
    "/generate-pdf",
    tags=["pdf"],
    response_class=Response,
    responses=PDF_RESPONSES,
    dependencies=[Depends(rate_limit)],
)
async def generate_pdf(request: PDFRequest) -> Response:
    """Generate a PDF from a public web page."""
    pdf_buffer = await _render(
        lambda: generate_pdf_from_url(
            str(request.currentPage),
            str(request.currentLanguage),
            width=request.size.width,
            height=request.size.height,
            page_format=request.format,
            orientation=request.orientation,
        ),
        mode="url",
        host=urlsplit(str(request.currentPage)).hostname,
        format=request.format,
    )
    return Response(
        content=pdf_buffer,
        media_type=PDF_MEDIA_TYPE,
        headers={"Content-Disposition": 'attachment; filename="generated.pdf"'},
    )


@router.post(
    "/generate-pdf-html",
    tags=["pdf"],
    response_class=Response,
    responses=PDF_RESPONSES,
    dependencies=[Depends(rate_limit)],
)
async def generate_pdf_html(request: PDFHtmlRequest) -> Response:
    """Generate an A4 PDF from a ready HTML page sent in the request.

    For pages behind a login: the caller renders the page itself and sends its HTML,
    so the browser here needs no session and no access to the caller's address.
    """
    pdf_buffer = await _render(
        lambda: generate_pdf_from_html(request.html, request.orientation),
        mode="html",
        htmlBytes=len(request.html.encode()),
    )
    return Response(
        content=pdf_buffer,
        media_type=PDF_MEDIA_TYPE,
        headers={"Content-Disposition": _content_disposition(request.filename)},
    )
