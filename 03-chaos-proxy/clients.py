"""Seven ways to do the same HTTP GET with the standard library. Most are wrong somewhere."""

from __future__ import annotations

import http.client
import io
import shutil
import socket
import threading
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


def total_deadline(port: int, seconds: float = 2) -> bytes:
    """One limit for everything. A timer closes the socket when time is up."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=seconds)
    connection.connect()
    sock = connection.sock  # http.client drops its own reference while the body is still coming
    late = threading.Event()

    def give_up() -> None:
        late.set()
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # already closed

    timer = threading.Timer(seconds, give_up)
    timer.start()
    try:
        connection.request("GET", "/")
        return connection.getresponse().read()  # raises IncompleteRead if the body is short
    except (OSError, http.client.HTTPException):
        if late.is_set():
            raise TimeoutError(f"no full response within {seconds} s") from None
        raise
    finally:
        timer.cancel()
        connection.close()


def deadline_and_retry(port: int, seconds: float = 2, attempts: int = 3) -> bytes:
    """Up to three attempts that share one deadline. Safe because GET changes nothing."""
    end = time.monotonic() + seconds
    for attempt in range(1, attempts + 1):
        try:
            return total_deadline(port, max(0.01, end - time.monotonic()))
        except (OSError, http.client.HTTPException):
            if attempt == attempts or time.monotonic() >= end:
                raise
            time.sleep(min(0.05 * 2**attempt, max(0, end - time.monotonic())))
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
