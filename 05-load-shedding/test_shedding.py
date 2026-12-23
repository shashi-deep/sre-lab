import asyncio
from concurrent.futures import ProcessPoolExecutor

import pytest
from loadtest import CAPACITY, run, summarise
from shedding import AdaptiveLimit, FixedLimit, PriorityLimit


def overload(name: str):
    replies, _ = asyncio.run(run(name, CAPACITY * 3, seconds=6))
    return summarise(replies, 3, 6)


def slow_backend(name: str):
    replies, _ = asyncio.run(run(name, CAPACITY * 0.75, seconds=7, slow=(1, 7, 4)))
    return summarise(replies, 3.5, 7)


@pytest.fixture(scope="module")
def measured():
    with ProcessPoolExecutor(4) as pool:
        names = ["no limit", "adaptive limit", "adaptive + priorities"]
        jobs = {("overload", name): pool.submit(overload, name) for name in names}
        for name in ("fixed limit of 40", "adaptive limit"):
            jobs["slow", name] = pool.submit(slow_backend, name)
        return {key: job.result() for key, job in jobs.items()}


def test_without_a_limit_overload_leaves_nothing_useful(measured):
    assert measured["overload", "no limit"].goodput < 0.1 * CAPACITY


@pytest.mark.parametrize("name", ["adaptive limit", "adaptive + priorities"])
def test_with_a_limit_the_server_stays_near_capacity(measured, name):
    assert measured["overload", name].goodput > 0.8 * CAPACITY


def test_priorities_protect_critical_requests(measured):
    assert measured["overload", "adaptive + priorities"].critical > 0.95
    assert measured["overload", "adaptive limit"].critical < 0.6


def test_only_the_adaptive_limit_survives_a_slow_backend(measured):
    fixed, adaptive = (
        measured["slow", name].goodput for name in ("fixed limit of 40", "adaptive limit")
    )
    assert adaptive > 0.7 * CAPACITY / 4
    assert fixed < 0.5 * adaptive


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def window(limiter, clock, latency: float) -> None:
    """One measuring window in which a single request finished."""
    clock.now += limiter.WINDOW
    limiter.finished(latency)


def test_adaptive_limit_shrinks_when_slow_and_grows_only_when_needed():
    clock = Clock()
    limiter = AdaptiveLimit(target=0.25, start=10, clock=clock)
    window(limiter, clock, 0.3)
    assert limiter.limit == 8
    window(limiter, clock, 0.1)
    assert limiter.limit == 8  # fast, but the limit was not in the way
    limiter.in_flight = 8
    assert not limiter.admit("critical")
    window(limiter, clock, 0.1)
    assert limiter.limit == 9


def test_adaptive_limit_never_reaches_zero():
    clock = Clock()
    limiter = AdaptiveLimit(target=0.25, start=10, clock=clock)
    for _ in range(50):
        window(limiter, clock, 1)
    assert limiter.limit == 1
    assert limiter.admit("critical")


def test_batch_work_leaves_room_for_critical_work():
    limiter = PriorityLimit(target=0.25, start=10)
    limiter.in_flight = 5
    assert not limiter.admit("batch")
    assert limiter.admit("critical")


def test_fixed_limit():
    limiter = FixedLimit(2)
    limiter.in_flight = 1
    assert limiter.admit("batch")
    limiter.in_flight = 2
    assert not limiter.admit("critical")
