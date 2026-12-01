"""Address policy and the egress proxy, without a browser."""

import asyncio

import pytest

from app.egress import (
    PROXY_VERDICT_HEADER,
    EgressProxy,
    _parse_request,
    check_url,
    is_public_ip,
    resolve_public,
)
from app.errors import BlockedAddressError, HostNotFoundError
from tests.helpers import LocalSite

# --- address policy ---------------------------------------------------------


@pytest.mark.parametrize(
    "address", ["8.8.8.8", "1.1.1.1", "93.184.215.14", "2606:4700:4700::1111", "::ffff:8.8.8.8"]
)
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_public_ip(address)


@pytest.mark.parametrize(
    ("address", "kind"),
    [
        ("127.0.0.1", "loopback"),
        ("10.0.0.5", "private"),
        ("172.16.3.4", "private"),
        ("192.168.1.1", "private"),
        ("169.254.169.254", "cloud metadata"),
        ("100.64.0.1", "carrier-grade NAT"),
        ("0.0.0.0", "unspecified"),
        ("224.0.0.1", "multicast"),
        ("255.255.255.255", "broadcast"),
        ("::1", "IPv6 loopback"),
        ("fd12::1", "IPv6 unique local (Railway private network)"),
        ("fe80::1%en0", "IPv6 link-local with zone"),
        ("::ffff:127.0.0.1", "IPv4-mapped loopback"),
        ("2002:7f00:1::", "6to4 wrapping 127.0.0.1"),
        ("64:ff9b::a00:1", "NAT64 wrapping 10.0.0.1"),
        ("2001:0:4136:e378:8000:63bf:3fff:fdd2", "Teredo"),
    ],
)
def test_internal_addresses_are_blocked(address: str, kind: str) -> None:
    assert not is_public_ip(address), kind


def test_resolve_returns_public_address() -> None:
    assert asyncio.run(resolve_public("8.8.8.8", 443)) == ["8.8.8.8"]


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
def test_resolve_rejects_internal_host(host: str) -> None:
    with pytest.raises(BlockedAddressError):
        asyncio.run(resolve_public(host, 80))


@pytest.mark.parametrize("host", ["", "does-not-exist.invalid"])
def test_resolve_reports_unknown_host(host: str) -> None:
    with pytest.raises(HostNotFoundError):
        asyncio.run(resolve_public(host, 80))


@pytest.mark.parametrize(
    "url", ["ftp://example.com/", "file:///etc/passwd", "http://127.0.0.1/", "http://[::1]:8000/"]
)
def test_check_url_rejects(url: str) -> None:
    with pytest.raises(BlockedAddressError):
        asyncio.run(check_url(url))


# --- request parsing --------------------------------------------------------


def test_parse_connect() -> None:
    host, port, to_client, to_upstream = _parse_request("CONNECT example.com:443 HTTP/1.1", "")
    assert (host, port) == ("example.com", 443)
    assert to_client.startswith(b"HTTP/1.1 200")
    assert to_upstream == b""


def test_parse_connect_ipv6() -> None:
    parsed = _parse_request("CONNECT [::1]:8443 HTTP/1.1", "")
    assert parsed is not None
    assert parsed[:2] == ("::1", 8443)


def test_parse_plain_http_rewrites_request() -> None:
    headers = "Host: example.com:8080\r\nProxy-Connection: keep-alive\r\nAccept: */*\r\n\r\n"
    parsed = _parse_request("GET http://example.com:8080/a/b?x=1 HTTP/1.1", headers)
    assert parsed is not None
    host, port, to_client, to_upstream = parsed
    request = to_upstream.decode()

    assert (host, port, to_client) == ("example.com", 8080, b"")
    assert request.startswith("GET /a/b?x=1 HTTP/1.1\r\n")
    assert "Host: example.com:8080\r\n" in request
    assert "Accept: */*\r\n" in request
    assert "Proxy-Connection" not in request
    assert request.endswith("Connection: close\r\n\r\n")


@pytest.mark.parametrize(
    "request_line",
    [
        "garbage",
        "GET /relative/path HTTP/1.1",
        "GET https://example.com/ HTTP/1.1",
        "CONNECT example.com:notaport HTTP/1.1",
        "CONNECT :443 HTTP/1.1",
    ],
)
def test_parse_rejects_malformed(request_line: str) -> None:
    assert _parse_request(request_line, "") is None


# --- proxy over raw sockets -------------------------------------------------


async def _allow_all(host: str, port: int) -> list[str]:
    return ["127.0.0.1"]


async def _send(proxy: EgressProxy, data: bytes) -> bytes:
    host, port = proxy.server.removeprefix("http://").split(":")
    reader, writer = await asyncio.open_connection(host, int(port))
    writer.write(data)
    await writer.drain()
    response = await asyncio.wait_for(reader.read(), 10)
    writer.close()
    return response


def _get(url: str) -> bytes:
    return f"GET {url} HTTP/1.1\r\nHost: test\r\n\r\n".encode()


def test_proxy_blocks_internal_address(internal_site: LocalSite) -> None:
    async def scenario() -> tuple[bytes, list[str]]:
        async with EgressProxy() as proxy:
            return await _send(proxy, _get(f"{internal_site.url}/secret")), proxy.blocked

    response, blocked = asyncio.run(scenario())

    assert response.startswith(b"HTTP/1.1 403")
    assert f"{PROXY_VERDICT_HEADER}: blocked".encode() in response
    assert blocked == ["127.0.0.1"]
    assert internal_site.hits == []


def test_proxy_forwards_allowed_request(internal_site: LocalSite) -> None:
    async def scenario() -> bytes:
        async with EgressProxy(resolver=_allow_all) as proxy:
            return await _send(proxy, _get(f"{internal_site.url}/hello?x=1"))

    response = asyncio.run(scenario())

    assert response.startswith(b"HTTP/1.0 200")
    assert b"TOP SECRET" in response
    assert internal_site.hits == ["/hello?x=1"]


def test_proxy_tunnels_connect(internal_site: LocalSite) -> None:
    async def scenario() -> bytes:
        async with EgressProxy(resolver=_allow_all) as proxy:
            request = (
                f"CONNECT 127.0.0.1:{internal_site.port} HTTP/1.1\r\n\r\n"
                "GET /tunnel HTTP/1.1\r\nHost: test\r\nConnection: close\r\n\r\n"
            )
            return await _send(proxy, request.encode())

    response = asyncio.run(scenario())

    assert response.startswith(b"HTTP/1.1 200 Connection Established\r\n\r\nHTTP/1.0 200")
    assert internal_site.hits == ["/tunnel"]


@pytest.mark.parametrize(
    ("request_bytes", "status", "verdict"),
    [
        (_get("http://does-not-exist.invalid/"), b"502", b"unreachable"),
        (b"nonsense\r\n\r\n", b"400", b"bad-request"),
    ],
)
def test_proxy_error_replies(request_bytes: bytes, status: bytes, verdict: bytes) -> None:
    async def scenario() -> bytes:
        async with EgressProxy() as proxy:
            return await _send(proxy, request_bytes)

    response = asyncio.run(scenario())

    assert response.startswith(b"HTTP/1.1 " + status)
    assert f"{PROXY_VERDICT_HEADER}: ".encode() + verdict in response


def test_proxy_reports_unreachable_port() -> None:
    async def scenario() -> bytes:
        async with EgressProxy(resolver=_allow_all) as proxy:
            return await _send(proxy, _get("http://127.0.0.1:9/"))  # nothing listens on port 9

    assert asyncio.run(scenario()).startswith(b"HTTP/1.1 502")
