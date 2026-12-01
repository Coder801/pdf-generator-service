"""Pure helpers of the rendering module."""

from types import SimpleNamespace

import pytest
from playwright.async_api import Error as PlaywrightError

from app.egress import PROXY_VERDICT_HEADER
from app.errors import BlockedAddressError, PageLoadError, ServiceError
from app.pdf_service import _check_proxy_verdict, _navigation_error, add_lang_param


@pytest.mark.parametrize(
    ("url", "lang", "expected"),
    [
        ("https://example.com/page", "en", "https://example.com/page?lang=en"),
        ("https://example.com/p?a=1", "uk", "https://example.com/p?a=1&lang=uk"),
        ("https://example.com/p?lang=ru&a=1", "en", "https://example.com/p?lang=en&a=1"),
        ("https://example.com/p#section", "de", "https://example.com/p?lang=de#section"),
    ],
)
def test_add_lang_param(url: str, lang: str, expected: str) -> None:
    assert add_lang_param(url, lang) == expected


def _proxy(*blocked: str) -> SimpleNamespace:
    return SimpleNamespace(blocked=list(blocked))


@pytest.mark.parametrize(
    ("message", "blocked", "error_type"),
    [
        ("net::ERR_TUNNEL_CONNECTION_FAILED at https://x", ("10.0.0.1",), BlockedAddressError),
        ("net::ERR_TUNNEL_CONNECTION_FAILED at https://x", (), PageLoadError),
        ("net::ERR_CERT_DATE_INVALID at https://x", (), PageLoadError),
        ("net::ERR_CONNECTION_REFUSED at https://x", ("10.0.0.1",), PageLoadError),
        ("Target page, context or browser has been closed", (), ServiceError),
    ],
)
def test_navigation_error(message: str, blocked: tuple, error_type: type) -> None:
    error = _navigation_error(PlaywrightError(message), _proxy(*blocked))
    assert type(error) is error_type


@pytest.mark.parametrize(
    ("headers", "error_type"),
    [
        ({PROXY_VERDICT_HEADER: "blocked"}, BlockedAddressError),
        ({PROXY_VERDICT_HEADER: "unreachable"}, PageLoadError),
    ],
)
def test_proxy_verdict_raises(headers: dict, error_type: type) -> None:
    with pytest.raises(error_type):
        _check_proxy_verdict(SimpleNamespace(headers=headers))


@pytest.mark.parametrize("response", [None, SimpleNamespace(headers={"server": "nginx"})])
def test_proxy_verdict_passes_site_responses(response: object) -> None:
    _check_proxy_verdict(response)
