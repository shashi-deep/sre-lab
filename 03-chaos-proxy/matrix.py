"""Run a client through the proxy and say what happened."""

from __future__ import annotations

import http.server
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass

from chaosproxy import FAULTS, Proxy

BODY = bytes(range(32, 127)) * 40  # 3800 bytes, so a missing piece is easy to spot
GIVE_UP = 4  # seconds until a client that is still waiting counts as hung


class Handler(http.server.BaseHTTPRequestHandler):
    wbufsize = 65536  # send headers and body together, which is kind to careless clients

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, *args) -> None:
        pass


@contextmanager
def origin():
    """A healthy HTTP server. Every fault comes from the proxy."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address
    finally:
        server.shutdown()
        server.server_close()


@dataclass(frozen=True)
class Outcome:
    kind: str  # ok, wrong, error or hung
    seconds: float
    detail: str
    connections: int


def attempt(client, address, fault: str) -> Outcome:
    result: dict = {}

    def work() -> None:
        try:
            result["body"] = client(proxy.port)
        except Exception as error:  # the matrix reports whatever the client raises
            result["error"] = error

    with Proxy(address, FAULTS[fault]) as proxy:
        started = time.perf_counter()
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(GIVE_UP)
        seconds = time.perf_counter() - started
        if thread.is_alive():
            return Outcome("hung", seconds, "still waiting", proxy.connections)
        if "error" in result:
            name = type(result["error"]).__name__
            return Outcome("error", seconds, name, proxy.connections)
        if result["body"] != BODY:
            detail = f"{len(result['body'])} of {len(BODY)} bytes"
            return Outcome("wrong", seconds, detail, proxy.connections)
        return Outcome("ok", seconds, "", proxy.connections)
