"""Rate limiter, client IP detection and browser slots."""

import asyncio

import pytest
from starlette.requests import Request

import app.limits as limits
from app.errors import ServiceBusyError
from app.limits import RateLimiter, RenderSlots, client_ip


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_rate_limiter_allows_up_to_limit_then_asks_to_wait() -> None:
    clock = FakeClock()
    limiter = RateLimiter(2, window=60, clock=clock)

    assert limiter.hit("a") == 0
    clock.now = 10
    assert limiter.hit("a") == 0
    clock.now = 15
    assert limiter.hit("a") == pytest.approx(45)  # the first hit expires at 60


def test_rate_limiter_window_slides() -> None:
    clock = FakeClock()
    limiter = RateLimiter(1, window=60, clock=clock)

    assert limiter.hit("a") == 0
    clock.now = 59
    assert limiter.hit("a") > 0
    clock.now = 60
    assert limiter.hit("a") == 0


def test_rejected_hits_are_not_counted() -> None:
    clock = FakeClock()
    limiter = RateLimiter(1, window=60, clock=clock)
    limiter.hit("a")
    for second in range(1, 59):
        clock.now = second
        limiter.hit("a")
    clock.now = 60
    assert limiter.hit("a") == 0


def test_rate_limiter_counts_clients_separately() -> None:
    limiter = RateLimiter(1)
    assert limiter.hit("a") == 0
    assert limiter.hit("b") == 0
    assert limiter.hit("a") > 0


def test_rate_limiter_forgets_idle_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "_MAX_TRACKED_CLIENTS", 2)
    clock = FakeClock()
    limiter = RateLimiter(5, window=60, clock=clock)
    limiter.hit("old-1")
    limiter.hit("old-2")
    clock.now = 120
    limiter.hit("new")

    assert set(limiter._hits) == {"new"}


def _request(forwarded: str | None, peer: str = "10.0.0.1") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


@pytest.mark.parametrize(
    ("forwarded", "hops", "expected"),
    [
        (None, 0, "10.0.0.1"),  # direct connection
        ("203.0.113.7", 0, "10.0.0.1"),  # header ignored when no proxy is trusted
        ("203.0.113.7", 1, "203.0.113.7"),  # behind one proxy
        ("spoofed, 203.0.113.7", 1, "203.0.113.7"),  # client-written entries are skipped
        ("198.51.100.1, 203.0.113.7, 10.1.1.1", 2, "203.0.113.7"),  # two proxies
        ("203.0.113.7", 3, "203.0.113.7"),  # fewer entries than proxies
        ("", 1, "10.0.0.1"),  # empty header
    ],
)
def test_client_ip(forwarded: str | None, hops: int, expected: str) -> None:
    assert client_ip(_request(forwarded), hops) == expected


def test_client_ip_from_header_set_by_proxy() -> None:
    request = Request(
        {
            "type": "http",
            "headers": [(b"x-real-ip", b"203.0.113.9"), (b"x-forwarded-for", b"198.51.100.1")],
            "client": ("10.0.0.1", 1234),
        }
    )
    assert client_ip(request, 1, "X-Real-IP") == "203.0.113.9"
    assert client_ip(_request(None), 0, "X-Real-IP") == "10.0.0.1"  # header missing


def test_client_ip_without_peer() -> None:
    request = Request({"type": "http", "headers": [], "client": None})
    assert client_ip(request, 0) == "unknown"


def test_render_slots_queue_and_timeout() -> None:
    async def scenario() -> None:
        slots = RenderSlots(1, wait_timeout=0.05)
        async with slots.acquire():
            with pytest.raises(ServiceBusyError):
                async with slots.acquire():
                    pass
        async with slots.acquire():  # free again after release
            pass

    asyncio.run(scenario())


def test_render_slots_release_on_error() -> None:
    async def scenario() -> None:
        slots = RenderSlots(1, wait_timeout=0.05)
        with pytest.raises(RuntimeError):
            async with slots.acquire():
                raise RuntimeError("render failed")
        async with slots.acquire():
            pass

    asyncio.run(scenario())
