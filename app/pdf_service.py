"""PDF rendering with headless Chromium (Playwright)."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from playwright.async_api import Browser, Page, Response, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.config import settings
from app.egress import PROXY_VERDICT_HEADER, EgressProxy, check_url
from app.errors import (
    BlockedAddressError,
    PageLoadError,
    RenderTimeoutError,
    ServiceError,
)
from app.models import Orientation, PageFormat

logger = logging.getLogger(__name__)

A4_WIDTH_PX = 794  # 210mm at 96 DPI
A4_HEIGHT_PX = 1123  # 297mm at 96 DPI

CHROMIUM_ARGS: list[str] = [
    # Required to run inside containers (no sandbox, small /dev/shm)
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    # WebRTC may send UDP around the proxy: forbid it
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
]


async def get_page_dimensions(page: Page) -> tuple[int, int]:
    """Return the ``(width, height)`` of the page ``<body>`` in px.

    Falls back to the default viewport size when the body has no bounding box.
    """
    content_handle = await page.query_selector("body")
    bounding_box = await content_handle.bounding_box()

    if not bounding_box:
        return settings.DEFAULT_VIEWPORT_WIDTH, settings.DEFAULT_VIEWPORT_HEIGHT

    return int(bounding_box["width"]), int(bounding_box["height"])


def add_lang_param(url: str, lang: str) -> str:
    """Return ``url`` with the ``lang`` query parameter set to ``lang``.

    An existing ``lang`` parameter is replaced; other parameters are kept.
    """
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    params["lang"] = [lang]

    new_query = urlencode(params, doseq=True)
    return urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            new_query,
            parsed.fragment,
        )
    )


@asynccontextmanager
async def _isolated_browser() -> AsyncIterator[tuple[Browser, EgressProxy]]:
    """Start Chromium whose only way to the network is an :class:`EgressProxy`.

    ``<-loopback>`` makes Chromium send even localhost requests through the proxy.
    """
    async with EgressProxy() as proxy, async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=CHROMIUM_ARGS,
            proxy={"server": proxy.server, "bypass": "<-loopback>"},
        )
        try:
            yield browser, proxy
        finally:
            await browser.close()


def _navigation_error(error: PlaywrightError, proxy: EgressProxy) -> ServiceError:
    """Translate a failed navigation into an error that is safe to show to the client."""
    logger.warning("Navigation failed: %s", error.message)
    if proxy.blocked and "ERR_TUNNEL_CONNECTION_FAILED" in error.message:
        return BlockedAddressError()  # an HTTPS redirect to a refused host
    if "net::ERR_" in error.message:
        return PageLoadError()
    return ServiceError()


def _check_proxy_verdict(response: Response | None) -> None:
    """Fail when the final response of the navigation was produced by the proxy itself."""
    verdict = response.headers.get(PROXY_VERDICT_HEADER) if response else None
    if verdict == "blocked":
        raise BlockedAddressError()  # a plain-HTTP redirect to a refused host
    if verdict:
        raise PageLoadError()


async def generate_pdf_from_html(html: str, orientation: Orientation = "portrait") -> bytes:
    """Print a ready HTML page to A4.

    The page lays itself out for A4 in mm: the viewport is as wide as the sheet at 96 dpi
    (794 px portrait, 1123 px landscape), so the scale is 1, and the @page rule of the page
    (size, margins, margin boxes) wins over the defaults (prefer_css_page_size).

    External resources referenced by the page load only from public addresses.
    """
    landscape = orientation == "landscape"
    width = A4_HEIGHT_PX if landscape else A4_WIDTH_PX
    height = A4_WIDTH_PX if landscape else A4_HEIGHT_PX

    async with _isolated_browser() as (browser, _):
        page = await browser.new_page(viewport={"width": width, "height": height})
        try:
            await page.set_content(html, wait_until="load", timeout=settings.NAVIGATION_TIMEOUT)
            # Embedded fonts are decoded asynchronously: print once they are ready
            await page.evaluate("document.fonts.ready.then(() => true)")
            await page.emulate_media(media="print")
            return await page.pdf(
                format="A4",
                landscape=landscape,
                print_background=True,
                prefer_css_page_size=True,
            )
        except PlaywrightTimeoutError as error:
            raise RenderTimeoutError() from error


async def generate_pdf_from_url(
    url: str,
    lang: str = "en",
    width: int = settings.DEFAULT_VIEWPORT_WIDTH,
    height: int = settings.DEFAULT_VIEWPORT_HEIGHT,
    page_format: PageFormat = "full",
    orientation: Orientation = "portrait",
) -> bytes:
    """Open ``url`` in headless Chromium and print it to PDF.

    Args:
        url: Address of the page to render.
        lang: Language code added to the URL as the ``lang`` query parameter.
        width: Viewport width in px.
        height: Viewport height in px.
        page_format: ``"full"`` prints one page as tall as the content;
            ``"a4"`` scales the layout to the sheet width and splits it into A4 pages.
        orientation: Sheet orientation for the ``"a4"`` format.

    Returns:
        The PDF document as bytes.

    Raises:
        HostNotFoundError, BlockedAddressError: the URL or a redirect cannot be rendered.
        PageLoadError, RenderTimeoutError: the page failed to load.
    """
    url_with_lang = add_lang_param(url, lang)
    # Fail fast with a clear error before starting a browser
    await check_url(url_with_lang)

    async with _isolated_browser() as (browser, proxy):
        page = await browser.new_page()

        try:
            await page.set_viewport_size({"width": width, "height": height})

            logger.info("Attempting to navigate to: %s", url_with_lang)
            try:
                response = await page.goto(
                    url_with_lang, wait_until="networkidle", timeout=settings.NAVIGATION_TIMEOUT
                )
            except PlaywrightTimeoutError:
                raise
            except PlaywrightError as error:
                raise _navigation_error(error, proxy) from error
            _check_proxy_verdict(response)
            logger.info("Successfully loaded: %s", url)

            await page.wait_for_selector("body", timeout=settings.DEFAULT_TIMEOUT)
            await asyncio.sleep(settings.PAGE_LOAD_DELAY)

            if page_format == "a4":
                # Scale down so the layout keeps the requested viewport width
                # and is split into A4 pages.
                landscape = orientation == "landscape"
                paper_width = A4_HEIGHT_PX if landscape else A4_WIDTH_PX
                scale = max(0.1, min(1.0, paper_width / width))
                return await page.pdf(
                    format="A4",
                    landscape=landscape,
                    scale=scale,
                    print_background=True,
                )

            _, content_height = await get_page_dimensions(page)
            return await page.pdf(
                width=f"{width}px",
                height=f"{content_height}px",
                print_background=True,
            )

        except PlaywrightTimeoutError as error:
            raise RenderTimeoutError() from error
