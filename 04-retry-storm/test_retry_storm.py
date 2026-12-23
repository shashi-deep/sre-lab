import asyncio
from concurrent.futures import ProcessPoolExecutor

import pytest
import services
from experiments import DATABASE_PER_SECOND, STRATEGIES, busiest, one_request, outage, together
from services import Breaker, Database, Policy, Stack

WATCHED = ["no retries", "4 tries in every layer", "+ 10% retry budget", "+ circuit breaker"]


def short_outage(name: str):
    return asyncio.run(outage(STRATEGIES[name], after=4))


@pytest.fixture(scope="module")
def outages():
    with ProcessPoolExecutor(4) as pool:
        return dict(zip(WATCHED, pool.map(short_outage, WATCHED), strict=True))


def test_four_attempts_in_three_layers_make_64():
    assert asyncio.run(one_request(STRATEGIES["4 tries in every layer"])) == 64


def test_retrying_in_one_layer_makes_4():
    assert asyncio.run(one_request(STRATEGIES["retry in one layer only"])) == 4


def test_plain_retries_keep_the_database_down_after_it_is_healthy(outages):
    storm = outages["4 tries in every layer"]
    assert storm.recovery is None
    assert storm.busiest_second > 3 * DATABASE_PER_SECOND


@pytest.mark.parametrize("name", ["no retries", "+ 10% retry budget", "+ circuit breaker"])
def test_limited_retries_recover(outages, name):
    assert outages[name].recovery is not None
    assert outages[name].recovery < 3
    assert outages[name].attempts < outages[name].users * 1.5


def test_the_budget_bounds_a_long_outage():
    async def attempts_per_request(requests: int) -> float:
        database = Database(DATABASE_PER_SECOND)
        database.failing = True
        async with Stack(database, STRATEGIES["+ 10% retry budget"]) as user:
            for _ in range(requests // 50):
                await asyncio.gather(*(user.call() for _ in range(50)))
        return len(database.arrivals) / requests

    # Three layers at 10% each: at most 1.1 ** 3 = 1.33, plus the saved-up burst.
    assert asyncio.run(attempts_per_request(500)) < 1.5


def test_jitter_spreads_the_retries():
    _, plain = asyncio.run(together(Policy(backoff=0.2)))
    _, jittered = asyncio.run(together(Policy(backoff=0.2, jitter=True)))
    assert plain >= 95
    assert jittered < 0.8 * plain


def test_breaker_opens_and_lets_one_test_call_through(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(services.time, "perf_counter", lambda: now[0])
    breaker = Breaker(failures=2, cooldown=0.5)
    breaker.record(False)
    assert breaker.allow()
    breaker.record(False)
    assert not breaker.allow()
    now[0] += 0.6
    assert breaker.allow()
    assert not breaker.allow()
    breaker.record(True)
    assert breaker.allow() and breaker.allow()


def test_busiest_window():
    assert busiest([0, 0.4, 0.9, 1.5, 1.6], 1.0) == 3
    assert busiest([], 1.0) == 0
