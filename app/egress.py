"""Keeps the headless browser away from internal networks (SSRF protection).

Every connection the browser makes goes through :class:`EgressProxy`, a small HTTP forward
proxy started for each render. The proxy resolves host names itself, refuses any host that
resolves to a non-public address and then connects to the very address it has checked.
This covers the page, its redirects, subresources, ``fetch``, WebSockets and DNS rebinding.
"""

import asyncio
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable
from contextlib import suppress
from urllib.parse import urlsplit

from app.errors import BlockedAddressError, HostNotFoundError

logger = logging.getLogger(__name__)

#: Header the proxy adds to its own error responses, so the caller can tell them apart
#: from responses of the target site.
PROXY_VERDICT_HEADER = "x-egress-proxy"

CONNECT_TIMEOUT = 10  # seconds
HEADER_TIMEOUT = 10  # seconds
MAX_HEADER_BYTES = 64 * 1024
_CHUNK = 64 * 1024

#: Request headers that only make sense between the browser and the proxy.
_HOP_BY_HOP = {"connection", "keep-alive", "proxy-connection", "proxy-authorization"}

_NAT64 = ipaddress.ip_network("64:ff9b::/96")

Resolver = Callable[[str, int], Awaitable[list[str]]]


def is_public_ip(address: str) -> bool:
    """Whether ``address`` is a public unicast address the browser may connect to.

    Rejects loopback, private, link-local (cloud metadata), carrier-grade NAT, reserved and
    multicast ranges, also when they are wrapped in IPv6 (IPv4-mapped, 6to4, NAT64, Teredo).
    """
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop an IPv6 zone index
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return is_public_ip(str(ip.ipv4_mapped))
        if ip.sixtofour:
            return is_public_ip(str(ip.sixtofour))
        if ip in _NAT64:
            return is_public_ip(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        if ip.teredo:
            return False
    return ip.is_global and not ip.is_multicast


async def resolve_public(host: str, port: int) -> list[str]:
    """Resolve ``host`` and return its addresses, IPv4 first.

    Raises:
        HostNotFoundError: the name does not resolve.
        BlockedAddressError: at least one of the addresses is not public.
    """
    if not host:
        raise HostNotFoundError()
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as error:
        raise HostNotFoundError() from error

    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addresses:
        raise HostNotFoundError()
    if not all(is_public_ip(address) for address in addresses):
        raise BlockedAddressError()
    return sorted(addresses, key=lambda address: ":" in address)


async def check_url(url: str) -> None:
    """Fail early when ``url`` cannot be rendered: wrong scheme, unknown or non-public host."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedAddressError()
    default_port = 443 if parts.scheme == "https" else 80
    await resolve_public(parts.hostname, parts.port or default_port)


class EgressProxy:
    """HTTP forward proxy on 127.0.0.1 that connects only to public addresses.

    Usage::

        async with EgressProxy() as proxy:
            browser = await chromium.launch(proxy={"server": proxy.server})

    ``proxy.blocked`` lists the hosts that were refused while the proxy was running.
    """

    def __init__(self, resolver: Resolver | None = None):
        self._resolve = resolver or resolve_public
        self._server: asyncio.Server | None = None
        self._streams: set[asyncio.StreamWriter] = set()
        self.blocked: list[str] = []

    @property
    def server(self) -> str:
        """Proxy address in the form Chromium expects, e.g. ``http://127.0.0.1:53124``."""
        assert self._server is not None, "the proxy is not running"
        host, port = self._server.sockets[0].getsockname()[:2]
        return f"http://{host}:{port}"

    async def __aenter__(self) -> "EgressProxy":
        self._server = await asyncio.start_server(
            self._handle, "127.0.0.1", 0, limit=MAX_HEADER_BYTES
        )
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        assert self._server is not None
        self._server.close()
        for stream in list(self._streams):
            stream.close()
        await self._server.wait_closed()

    # -- connection handling -------------------------------------------------

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._streams.add(writer)
        upstream_writer: asyncio.StreamWriter | None = None
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEADER_TIMEOUT)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, OSError):
                return

            request_line, _, header_block = head.decode("latin-1").partition("\r\n")
            parsed = _parse_request(request_line, header_block)
            if parsed is None:
                await _reply(writer, 400, "Bad Request", "bad-request")
                return
            host, port, reply_to_client, send_upstream = parsed

            try:
                addresses = await self._resolve(host, port)
            except BlockedAddressError:
                self.blocked.append(host)
                logger.warning("Blocked browser connection to %s:%s", host, port)
                await _reply(writer, 403, "Forbidden", "blocked")
                return
            except HostNotFoundError:
                await _reply(writer, 502, "Bad Gateway", "unreachable")
                return

            upstream = await _connect(addresses, port)
            if upstream is None:
                await _reply(writer, 502, "Bad Gateway", "unreachable")
                return
            upstream_reader, upstream_writer = upstream
            self._streams.add(upstream_writer)

            if reply_to_client:
                writer.write(reply_to_client)
                await writer.drain()
            if send_upstream:
                upstream_writer.write(send_upstream)
                await upstream_writer.drain()

            await asyncio.gather(_pipe(reader, upstream_writer), _pipe(upstream_reader, writer))
        except OSError:
            pass
        finally:
            for stream in (writer, upstream_writer):
                if stream is not None:
                    stream.close()
                    self._streams.discard(stream)


def _parse_request(request_line: str, header_block: str) -> tuple[str, int, bytes, bytes] | None:
    """Parse a proxy request.

    Returns ``(host, port, bytes for the client, bytes for the upstream)`` or ``None`` when
    the request is malformed. ``CONNECT`` opens a tunnel (HTTPS, WebSockets); any other
    method is a plain HTTP request in absolute form, rewritten for the origin server.
    """
    try:
        method, target, version = request_line.split(" ", 2)
    except ValueError:
        return None

    if method.upper() == "CONNECT":
        parts = urlsplit(f"//{target}")
        try:
            port = parts.port or 443
        except ValueError:
            return None
        if not parts.hostname:
            return None
        return parts.hostname, port, b"HTTP/1.1 200 Connection Established\r\n\r\n", b""

    parts = urlsplit(target)
    try:
        port = parts.port or 80
    except ValueError:
        return None
    if parts.scheme != "http" or not parts.hostname:
        return None

    path = parts.path or "/"
    if parts.query:
        path += f"?{parts.query}"
    headers = [
        line
        for line in header_block.split("\r\n")
        if line and line.split(":", 1)[0].strip().lower() not in _HOP_BY_HOP
    ]
    # One request per connection keeps the proxy simple: no need to parse HTTP framing.
    request = f"{method} {path} {version}\r\n" + "".join(f"{h}\r\n" for h in headers)
    request += "Connection: close\r\n\r\n"
    return parts.hostname, port, b"", request.encode("latin-1")


async def _connect(
    addresses: list[str], port: int
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
    """Connect to the first reachable address."""
    for address in addresses:
        with suppress(OSError, TimeoutError):
            return await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_TIMEOUT)
    return None


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Copy bytes until either side closes, then close the writer."""
    try:
        while data := await reader.read(_CHUNK):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


async def _reply(writer: asyncio.StreamWriter, status: int, reason: str, verdict: str) -> None:
    body = f"{status} {reason}\n".encode()
    head = (
        f"HTTP/1.1 {status} {reason}\r\n"
        f"{PROXY_VERDICT_HEADER}: {verdict}\r\n"
        "Content-Type: text/plain\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    )
    writer.write(head.encode() + body)
    with suppress(OSError):
        await writer.drain()
