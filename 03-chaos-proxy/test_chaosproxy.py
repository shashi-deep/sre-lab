import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from chaosproxy import FAULTS, Proxy
from clients import CLIENTS, REQUEST, total_deadline
from matrix import BODY, attempt, origin

# ok, WRONG data, Error, Hung. Columns in the order of FAULTS:
# none, latency, stall, reset, reset-midway, cut, slow-close, partial, dribble
EXPECTED = {
    "one_recv": "o o H E W W o W W",
    "read_until_close": "o o H E E W H o H",
    "no_timeout": "o o H E E E o o H",
    "read_timeout": "o o E E E E o o H",
    "stream_to_file": "o o E E E W o o H",
    "total_deadline": "o o E E E E o o E",
    "deadline_and_retry": "o o E o o E o o E",
}
KINDS = {"o": "ok", "W": "wrong", "E": "error", "H": "hung"}
CELLS = [
    (client, fault, KINDS[letter])
    for client in CLIENTS
    for fault, letter in zip(FAULTS, EXPECTED[client.__name__].split(), strict=True)
]


@pytest.fixture(scope="module")
def results():
    with origin() as address, ThreadPoolExecutor(12) as pool:
        jobs = {(c, f): pool.submit(attempt, c, address, f) for c, f, _ in CELLS}
        return {key: job.result() for key, job in jobs.items()}


@pytest.mark.parametrize(
    "client, fault, kind", CELLS, ids=[f"{c.__name__}-{f}" for c, f, _ in CELLS]
)
def test_matrix(results, client, fault, kind):
    outcome = results[client, fault]
    assert outcome.kind == kind, outcome


@pytest.mark.parametrize("client", CLIENTS[-2:])
def test_a_deadline_always_answers_in_time(results, client):
    slowest = max(results[client, fault].seconds for fault in FAULTS)
    assert slowest < 3


def test_retries_are_bounded(results):
    by_fault = {fault: results[CLIENTS[-1], fault].connections for fault in FAULTS}
    assert by_fault["reset"] == 2
    assert by_fault["cut"] == 3
    assert by_fault["stall"] == 1  # the first attempt used the whole deadline


def fetch(port: int) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
        sock.sendall(REQUEST)
        response = b""
        while data := sock.recv(65536):
            response += data
    return response


def test_reset_is_a_real_rst_and_hits_only_the_first_connection():
    with origin() as address, Proxy(address, FAULTS["reset"]) as proxy:
        with pytest.raises(ConnectionResetError):
            fetch(proxy.port)
        assert fetch(proxy.port).endswith(BODY)


def test_partial_writes_lose_nothing():
    with origin() as address, Proxy(address, FAULTS["partial"]) as proxy:
        assert fetch(proxy.port).endswith(BODY)


def raw_server(answer):
    """Accept one connection, pass it to `answer` in a thread, and return the address."""
    listener = socket.create_server(("127.0.0.1", 0))

    def work() -> None:
        with listener, listener.accept()[0] as client:
            answer(client)

    threading.Thread(target=work, daemon=True).start()
    return listener.getsockname()


def test_the_end_of_the_request_reaches_the_server():
    def echo_after_eof(client):
        received = b""
        while data := client.recv(100):
            received += data
        client.sendall(received.upper())

    with Proxy(raw_server(echo_after_eof), FAULTS["none"]) as proxy:
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as sock:
            sock.sendall(b"all of it")
            sock.shutdown(socket.SHUT_WR)
            assert sock.recv(100) == b"ALL OF IT"


def test_finished_connections_are_forgotten():
    with origin() as address, Proxy(address, FAULTS["none"]) as proxy:
        for _ in range(3):
            fetch(proxy.port)
        end = time.monotonic() + 3
        while proxy.tasks and time.monotonic() < end:
            time.sleep(0.01)
        assert proxy.connections == 3 and not proxy.tasks


@pytest.mark.parametrize("pause", [0.05, 5])
def test_the_deadline_applies_after_the_first_data(pause):
    """Without a Content-Length, a body that the client cuts off looks complete."""

    def drip(client):
        client.recv(1000)
        time.sleep(0.4)
        client.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
        try:
            for _ in range(30):
                client.sendall(b"x")
                time.sleep(pause)
        except OSError:
            pass  # the client has gone

    started = time.monotonic()
    with pytest.raises(TimeoutError):
        total_deadline(raw_server(drip)[1], 0.6)
    assert time.monotonic() - started < 0.85


def test_the_deadline_includes_the_time_to_connect(monkeypatch):
    connect = socket.create_connection

    def slow_connect(*args, **kwargs):
        time.sleep(0.5)
        return connect(*args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", slow_connect)
    with origin() as address, Proxy(address, FAULTS["stall"]) as proxy:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            total_deadline(proxy.port, 0.8)
        assert time.monotonic() - started < 1.1
