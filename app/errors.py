"""Errors returned to API clients.

Each error has an HTTP status, a stable machine-readable ``code`` and a message that is safe
to show to people. Internal details (stack traces, browser messages) only go to the logs.
"""


class ServiceError(Exception):
    """Base class: an unexpected failure while generating the PDF."""

    status_code: int = 500
    code: str = "render_failed"
    message: str = "Failed to generate PDF."

    def __init__(self, message: str | None = None, *, headers: dict[str, str] | None = None):
        self.message = message or type(self).message
        self.headers = headers or {}
        super().__init__(self.message)


class BlockedAddressError(ServiceError):
    """The page or one of its redirects points to a non-public address."""

    status_code = 400
    code = "blocked_address"
    message = "This address is not allowed. Only public internet addresses can be rendered."


class HostNotFoundError(ServiceError):
    """The host name does not resolve."""

    status_code = 400
    code = "host_not_found"
    message = "This address could not be found. Check the URL."


class PageLoadError(ServiceError):
    """The browser could not load the page (connection refused, bad certificate, ...)."""

    status_code = 502
    code = "page_load_failed"
    message = "The page could not be loaded."


class RenderTimeoutError(ServiceError):
    """Loading or printing the page took too long."""

    status_code = 504
    code = "timeout"
    message = "The page took too long to load."


class ServiceBusyError(ServiceError):
    """All browser slots stayed busy for longer than the queue timeout."""

    status_code = 503
    code = "busy"
    message = "The service is busy right now. Please try again in a moment."


class RateLimitedError(ServiceError):
    """The client sent too many requests."""

    status_code = 429
    code = "rate_limited"
    message = "Too many requests. Please try again later."
