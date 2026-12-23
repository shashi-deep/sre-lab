"""Different ways to make the same HTTP GET with the standard library, most of them faulty."""

from __future__ import annotations

import contextlib
import http.client
import io
import shutil
import socket
import time
import urllib.request

REQUEST = b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n"


def one_recv(port: int) -> bytes:
    """Assumes that one recv() returns the whole response."""
    with socket.create_connection(("127.0.0.1", port)) as sock:
        sock.sendall(REQUEST)
        return sock.recv(1 << 20).partition(b"\r\n\r\n")[2]


def read_until_close(port: int) -> bytes:
    """Ignores Content-Length and waits for the server to hang up."""
    with socket.create_connection(("127.0.0.1", port)) as sock:
        sock.sendall(REQUEST)
        response = b""
        while data := sock.recv(65536):
            response += data
        return response.partition(b"\r\n\r\n")[2]


def no_timeout(port: int) -> bytes:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as response:
        return response.read()


def read_timeout(port: int) -> bytes:
    """timeout=1 limits each wait for data, not the whole request."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as response:
        return response.read()


def stream_to_file(port: int) -> bytes:
    """The usual way to download a file without holding it in memory."""
    file = io.BytesIO()
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as response:
        shutil.copyfileobj(response, file)
    return file.getvalue()


class DeadlineSocket(socket.socket):
    """Every wait for data gets only the time that is left until `end`."""

    end = 0.0

    def recv_into(self, *args) -> int:
        left = self.end - time.monotonic()
        if left <= 0:
            raise TimeoutError("the deadline has passed")
        self.settimeout(left)
        return super().recv_into(*args)


def total_deadline(port: int, seconds: float = 2) -> bytes:
    """One limit for connecting, the headers and the body together."""
    end = time.monotonic() + seconds
    raw = socket.create_connection(("127.0.0.1", port), timeout=seconds)
    sock = DeadlineSocket(fileno=raw.detach())
    sock.end = end
    sock.settimeout(max(0.01, end - time.monotonic()))  # for sending the request
    connection = http.client.HTTPConnection("127.0.0.1", port)
    connection.sock = sock
    with contextlib.closing(connection):
        connection.request("GET", "/")
        with connection.getresponse() as response:
            return response.read()  # raises IncompleteRead if the body is short


def deadline_and_retry(port: int, seconds: float = 2, attempts: int = 3) -> bytes:
    """Up to three attempts that share one deadline. Safe because GET changes nothing."""
    end = time.monotonic() + seconds
    for attempt in range(1, attempts + 1):
        try:
            return total_deadline(port, end - time.monotonic())
        except (OSError, http.client.HTTPException):
            pause = 0.05 * 2**attempt
            if attempt == attempts or time.monotonic() + pause >= end:
                raise
            time.sleep(pause)
    raise AssertionError("unreachable")


CLIENTS = [
    one_recv,
    read_until_close,
    no_timeout,
    read_timeout,
    stream_to_file,
    total_deadline,
    deadline_and_retry,
]
