"""Request and response schemas of the API."""

from typing import Literal

from pydantic import BaseModel, Field, HttpUrl

#: Upper limit for the HTML payload: a report with an embedded font and drawings fits well.
MAX_HTML_BYTES = 20 * 1024 * 1024

#: Viewport bounds: below a phone screen or above 5K the result is not useful,
#: and huge viewports cost a lot of memory.
VIEWPORT_MIN_WIDTH, VIEWPORT_MAX_WIDTH = 320, 5120
VIEWPORT_MIN_HEIGHT, VIEWPORT_MAX_HEIGHT = 200, 5120

PageFormat = Literal["full", "a4"]
Orientation = Literal["portrait", "landscape"]


class PDFSize(BaseModel):
    """Browser viewport size used to render the page, in CSS pixels."""

    width: int = Field(
        ge=VIEWPORT_MIN_WIDTH,
        le=VIEWPORT_MAX_WIDTH,
        description="Viewport width in px; also the PDF page width in `full` format.",
    )
    height: int = Field(
        ge=VIEWPORT_MIN_HEIGHT, le=VIEWPORT_MAX_HEIGHT, description="Viewport height in px."
    )


class PDFRequest(BaseModel):
    """Request model for PDF generation from a public URL."""

    currentPage: HttpUrl = Field(description="URL of the page to render.")
    currentLanguage: str = Field(
        default="en",
        max_length=16,
        description="Language code, appended to the URL as the `lang` query parameter.",
    )
    size: PDFSize
    format: PageFormat = Field(
        default="full",
        description=(
            "`full` — one continuous page of the content height; `a4` — split into A4 sheets."
        ),
    )
    orientation: Orientation = Field(
        default="portrait",
        description="Sheet orientation, used with the `a4` format.",
    )


class PDFHtmlRequest(BaseModel):
    """Request model for PDF generation from a ready HTML page.

    The page is printed as it is: its own @page rule sets the paper, margins and the
    margin boxes (page numbers); scripts and external files are not needed.
    """

    html: str = Field(
        min_length=1,
        max_length=MAX_HTML_BYTES,
        description=(
            "Complete, self-contained HTML document (inline CSS, embedded fonts and images)."
        ),
    )
    orientation: Orientation = Field(default="portrait", description="A4 sheet orientation.")
    filename: str = Field(
        default="document.pdf",
        max_length=200,
        description="Name of the downloaded file; `.pdf` is appended when missing.",
    )


class ErrorResponse(BaseModel):
    """Body of an error response."""

    detail: str = Field(description="Message that can be shown to people.")
    code: str = Field(description="Stable machine-readable error code.")


class HealthCheckResponse(BaseModel):
    """Response model for health check endpoint."""

    status: str
    service: str
    dev_mode: bool
