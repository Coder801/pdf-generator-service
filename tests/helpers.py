"""Test helpers: local HTTP sites and PDF inspection."""

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

#: ``(status, headers, body)`` for a request path.
Responder = Callable[[str], tuple[int, dict[str, str], bytes]]

A4_POINTS = (595.0, 842.0)
A5_POINTS = (420.0, 595.0)


@dataclass
class LocalSite:
    """HTTP server on 127.0.0.1 that records every path it was asked for."""

    responder: Responder
    hits: list[str] = field(default_factory=list)
    _server: ThreadingHTTPServer | None = None

    @property
    def port(self) -> int:
        assert self._server is not None
        return self._server.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "LocalSite":
        site = self

        class Handler(BaseHTTPRequestHandler):
            def _respond(self) -> None:
                site.hits.append(self.path)
                status, headers, body = site.responder(self.path)
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _respond

            def log_message(self, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


def html(body: str) -> tuple[int, dict[str, str], bytes]:
    """A ``200 text/html`` response."""
    return 200, {"Content-Type": "text/html; charset=utf-8"}, body.encode()


def pdf_page_count(data: bytes) -> int:
    """Number of pages, from the ``/Count`` entry of the page tree."""
    match = re.search(rb"/Count (\d+)", data)
    assert match, "no page tree in the PDF"
    return int(match.group(1))


def pdf_page_size(data: bytes) -> tuple[float, float]:
    """Size of the first page in points, from its ``/MediaBox``."""
    match = re.search(rb"/MediaBox \[\s*0 0 ([\d.]+) ([\d.]+)\s*\]", data)
    assert match, "no MediaBox in the PDF"
    return float(match.group(1)), float(match.group(2))


def same_size(actual: tuple[float, float], expected: tuple[float, float], tolerance=2.0) -> bool:
    """Whether two page sizes match within ``tolerance`` points."""
    return all(abs(a - e) <= tolerance for a, e in zip(actual, expected, strict=True))
