"""Request rate limiting and the limit on concurrently running browsers."""

import asyncio
import math
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import Request

from app.config import settings
from app.errors import RateLimitedError, ServiceBusyError

#: Drop idle clients from memory once this many are tracked.
_MAX_TRACKED_CLIENTS = 10_000


class RateLimiter:
    """Sliding-window limiter: at most ``limit`` hits per ``window`` seconds for each key.

    State lives in process memory, so the limit applies to each instance of the service.
    """

    def __init__(
        self, limit: int, window: float = 60.0, clock: Callable[[], float] = time.monotonic
    ):
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str) -> float:
        """Register a hit for ``key``.

        Returns ``0`` when the hit is allowed, otherwise the number of seconds until the
        next hit will be allowed (the rejected hit is not counted).
        """
        now = self._clock()
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - self.window:
            hits.popleft()

        if len(hits) >= self.limit:
            return hits[0] + self.window - now

        hits.append(now)
        if len(self._hits) > _MAX_TRACKED_CLIENTS:
            self._prune(now)
        return 0.0

    def _prune(self, now: float) -> None:
        stale = [
            key for key, hits in self._hits.items() if not hits or hits[-1] <= now - self.window
        ]
        for key in stale:
            del self._hits[key]


class RenderSlots:
    """Limits how many browsers run at once; extra requests wait in a queue."""

    def __init__(self, size: int, wait_timeout: float):
        self._semaphore = asyncio.Semaphore(size)
        self.wait_timeout = wait_timeout

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[None]:
        """Hold a slot for the duration of the block.

        Raises:
            ServiceBusyError: no slot became free within ``wait_timeout`` seconds.
        """
        try:
            await asyncio.wait_for(self._semaphore.acquire(), self.wait_timeout)
        except TimeoutError as error:
            raise ServiceBusyError() from error
        try:
            yield
        finally:
            self._semaphore.release()


def client_ip(request: Request, trusted_proxy_hops: int, client_ip_header: str = "") -> str:
    """Return the address of the client that sent ``request``.

    - ``client_ip_header`` set: the value of that header, written by a trusted proxy;
    - ``trusted_proxy_hops`` > 0: the entry of ``X-Forwarded-For`` at that position counting
      from the right (entries further left are written by the client and cannot be trusted);
    - otherwise: the address of the TCP connection.
    """
    if client_ip_header and (value := request.headers.get(client_ip_header, "").strip()):
        return value
    if trusted_proxy_hops > 0:
        forwarded = request.headers.get("x-forwarded-for", "")
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if hops:
            return hops[-trusted_proxy_hops] if len(hops) >= trusted_proxy_hops else hops[0]
    return request.client.host if request.client else "unknown"


rate_limiter = RateLimiter(settings.RATE_LIMIT_PER_MINUTE)
render_slots = RenderSlots(settings.MAX_CONCURRENT_RENDERS, settings.RENDER_QUEUE_TIMEOUT)


async def rate_limit(request: Request) -> None:
    """FastAPI dependency that rejects clients exceeding ``RATE_LIMIT_PER_MINUTE``."""
    if rate_limiter.limit <= 0:
        return
    key = client_ip(request, settings.TRUSTED_PROXY_HOPS, settings.CLIENT_IP_HEADER)
    retry_after = rate_limiter.hit(key)
    if retry_after:
        raise RateLimitedError(headers={"Retry-After": str(math.ceil(retry_after))})
