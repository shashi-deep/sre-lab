"""Measured experiments with retry policies. Counts come from the database's log of arrivals."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass

from services import Client, Database, Policy, Stack

ONE_TRY = Policy(attempts=1)
JITTERED = Policy(backoff=0.05, jitter=True)


def everywhere(policy: Policy) -> dict[str, Policy]:
    return dict.fromkeys(("web", "app", "data"), policy)


STRATEGIES = {
    "no retries": everywhere(ONE_TRY),
    "4 tries in every layer": everywhere(Policy()),
    "+ backoff": everywhere(Policy(backoff=0.05)),
    "+ backoff and jitter": everywhere(JITTERED),
    "retry in one layer only": {**everywhere(ONE_TRY), "data": JITTERED},
    "+ 10% retry budget": everywhere(Policy(backoff=0.05, jitter=True, budget=0.1)),
    "+ circuit breaker": everywhere(Policy(backoff=0.05, jitter=True, breaker=True)),
}

USERS_PER_SECOND = 40
DATABASE_PER_SECOND = 160
STALL_START, STALL, AFTER = 2, 2, 8


async def one_request(policies: dict[str, Policy]) -> int:
    """How many times does the database hear about one user request while it is down?"""
    database = Database(DATABASE_PER_SECOND)
    database.failing = True
    async with Stack(database, policies) as user:
        user.timeout = 10
        await user.call()
        return len(database.arrivals)


@dataclass(frozen=True)
class Outage:
    users: int
    failed: int
    attempts: int
    busiest_second: int
    recovery: float | None  # seconds after the stall until 20 users in a row were served


async def outage(policies: dict[str, Policy], after: float = AFTER) -> Outage:
    """Steady users; the database freezes for two seconds and then is healthy again."""
    database = Database(DATABASE_PER_SECOND)
    async with Stack(database, policies) as user:
        begin = time.perf_counter()
        freeze, thaw = begin + STALL_START, begin + STALL_START + STALL
        starts: list[float] = []
        calls = []
        for i in range(int((STALL_START + STALL + after) * USERS_PER_SECOND)):
            while (wait := begin + i / USERS_PER_SECOND - time.perf_counter()) > 0:
                await asyncio.sleep(wait)
            if time.perf_counter() >= freeze:
                database.stalled_until = thaw
            starts.append(time.perf_counter())
            calls.append(asyncio.create_task(user.call()))
        served = await asyncio.gather(*calls)

    recovery = None
    for i, started in enumerate(starts):
        if started >= thaw and len(served) >= i + 20 and all(served[i : i + 20]):
            recovery = started - thaw
            break
    return Outage(
        users=len(served),
        failed=served.count(False),
        attempts=len(database.arrivals),
        busiest_second=busiest(database.arrivals, 1.0),
        recovery=recovery,
    )


def busiest(times: list[float], width: float) -> int:
    """The most events in any window of this width."""
    best = first = 0
    for last, when in enumerate(times):
        while when - times[first] > width:
            first += 1
        best = max(best, last - first + 1)
    return best


async def together(policy: Policy, callers: int = 100) -> tuple[int, int]:
    """Many callers fail at the same instant. Returns (retries, most retries within 50 ms)."""
    database = Database(DATABASE_PER_SECOND)
    database.failing = True
    await database.start()
    client = Client(policy, 1.0, random.Random(1))
    await client.connect(database.port)
    await asyncio.gather(*(client.call() for _ in range(callers)))
    client.listener.cancel()
    client.writer.close()
    database.server.close()
    retries = database.arrivals[callers:]
    return len(retries), busiest(retries, 0.05)
