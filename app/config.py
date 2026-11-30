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


class Settings:
    """Application settings."""

    # --- Environment -------------------------------------------------------
    #: Development mode: allows CORS requests from any origin.
    DEV_MODE: bool = _env_flag("DEV_MODE")
    #: Comma-separated list of origins allowed to call the API (production).
    ALLOWED_ORIGINS: str = os.getenv("ALLOWED_ORIGINS", "")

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
