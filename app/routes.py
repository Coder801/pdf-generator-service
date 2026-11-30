"""HTTP endpoints of the service."""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

from app.config import STATIC_DIR, settings
from app.models import HealthCheckResponse, PDFHtmlRequest, PDFRequest
from app.pdf_service import generate_pdf_from_html, generate_pdf_from_url

PDF_MEDIA_TYPE = "application/pdf"

router = APIRouter()


def _content_disposition(filename: str) -> str:
    """Build an ``attachment`` header value that supports non-ASCII file names (RFC 6266)."""
    name = filename if filename.lower().endswith(".pdf") else f"{filename}.pdf"
    ascii_name = name.encode("ascii", "ignore").decode() or "document.pdf"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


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
    responses={200: {"content": {PDF_MEDIA_TYPE: {}}, "description": "The generated PDF file."}},
)
async def generate_pdf(request: PDFRequest) -> Response:
    """Generate a PDF from a public web page."""
    try:
        pdf_buffer = await generate_pdf_from_url(
            str(request.currentPage),
            str(request.currentLanguage),
            width=request.size.width,
            height=request.size.height,
            page_format=request.format,
            orientation=request.orientation,
        )

        return Response(
            content=pdf_buffer,
            media_type=PDF_MEDIA_TYPE,
            headers={"Content-Disposition": 'attachment; filename="generated.pdf"'},
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate PDF: {str(e)}") from e


@router.post(
    "/generate-pdf-html",
    tags=["pdf"],
    response_class=Response,
    responses={200: {"content": {PDF_MEDIA_TYPE: {}}, "description": "The generated PDF file."}},
)
async def generate_pdf_html(request: PDFHtmlRequest) -> Response:
    """Generate an A4 PDF from a ready HTML page sent in the request.

    For pages behind a login: the caller renders the page itself and sends its HTML,
    so the browser here needs no session and no access to the caller's address.
    """
    try:
        pdf_buffer = await generate_pdf_from_html(request.html, request.orientation)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate PDF: {str(e)}") from e

    return Response(
        content=pdf_buffer,
        media_type=PDF_MEDIA_TYPE,
        headers={"Content-Disposition": _content_disposition(request.filename)},
    )
