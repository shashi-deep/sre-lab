import socket
from concurrent.futures import ThreadPoolExecutor

import pytest
from chaosproxy import FAULTS, Proxy
from clients import CLIENTS, REQUEST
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
