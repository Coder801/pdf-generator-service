"""Application configuration.

Values that depend on the deployment are read from environment variables;
the rest are constants tuned for rendering pages with headless Chromium.
"""

import os
from pathlib import Path

#: Directory with the demo web interface and example documents.
STATIC_DIR = Path(__file__).parent / "static"


def _env_flag(name: str, default: str = "false") -> bool:
    """Return ``True`` when the environment variable equals ``"true"`` (case-insensitive)."""
    return os.getenv(name, default).lower() == "true"


def _env_int(name: str, default: int) -> int:
    """Return the environment variable as an integer, or ``default`` when it is not set."""
    value = os.getenv(name, "").strip()
    return int(value) if value else default


class Settings:
    """Application settings."""

    # --- Environment -------------------------------------------------------
    #: Development mode: allows CORS requests from any origin.
    DEV_MODE: bool = _env_flag("DEV_MODE")
    #: Comma-separated list of origins allowed to call the API (production).
    ALLOWED_ORIGINS: str = os.getenv("ALLOWED_ORIGINS", "")
    #: ``json`` for one JSON object per log line (production), ``text`` for terminals.
    LOG_FORMAT: str = os.getenv("LOG_FORMAT", "text").strip().lower()

    # --- Abuse protection --------------------------------------------------
    #: Requests per minute allowed from one client IP to the PDF endpoints; 0 disables.
    RATE_LIMIT_PER_MINUTE: int = _env_int("RATE_LIMIT_PER_MINUTE", 10)
    #: Header in which a trusted reverse proxy passes the client IP (``X-Real-IP`` on
    #: Railway). Set it only behind such a proxy: otherwise clients can forge it.
    CLIENT_IP_HEADER: str = os.getenv("CLIENT_IP_HEADER", "").strip()
    #: Number of reverse proxies in front of the service whose ``X-Forwarded-For`` entries
    #: are trusted to find the client IP; 0 uses the socket address.
    TRUSTED_PROXY_HOPS: int = _env_int("TRUSTED_PROXY_HOPS", 0)
    #: Browsers that may run at the same time. In Docker, 3 parallel renders of the report
    #: example peaked at about 420 MB for the whole container.
    MAX_CONCURRENT_RENDERS: int = _env_int("MAX_CONCURRENT_RENDERS", 3)
    #: How long a request may wait for a free browser before ``503``, in seconds.
    RENDER_QUEUE_TIMEOUT: int = _env_int("RENDER_QUEUE_TIMEOUT", 30)
    #: Upper bound for one render, from browser start to the finished PDF, in seconds.
    RENDER_TIMEOUT: int = _env_int("RENDER_TIMEOUT", 60)

    # --- Viewport (px) -----------------------------------------------------
    DEFAULT_VIEWPORT_WIDTH: int = 1440
    DEFAULT_VIEWPORT_HEIGHT: int = 800

    # --- Timeouts ----------------------------------------------------------
    #: Time to wait for ``<body>`` to appear, in milliseconds.
    DEFAULT_TIMEOUT: int = 10000
    #: Time to wait for navigation / content loading, in milliseconds.
    NAVIGATION_TIMEOUT: int = 30000
    #: Extra pause after the page has loaded (animations, lazy content), in seconds.
    PAGE_LOAD_DELAY: int = 2

    # --- App metadata ------------------------------------------------------
    APP_TITLE: str = "PDF Generator Service"
    APP_DESCRIPTION: str = "Generate PDFs from web pages using Playwright"
    APP_VERSION: str = "1.0.0"


settings = Settings()
