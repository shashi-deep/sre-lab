"""An open-loop load test: users keep coming at a fixed rate, however slow the server is."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from statistics import quantiles

from shedding import AdaptiveLimit, FixedLimit, NoLimit, PriorityLimit, Server

DEADLINE = 0.5  # users give up after this long, so a later answer is worth nothing
CAPACITY = Server.WORKERS / Server.WORK
CRITICAL_SHARE = 0.25

LIMITERS = {
    "no limit": NoLimit,
    "fixed limit of 40": lambda: FixedLimit(40),
    "adaptive limit": lambda: AdaptiveLimit(target=DEADLINE / 2),
    "adaptive + priorities": lambda: PriorityLimit(target=DEADLINE / 2),
}


@dataclass(frozen=True)
class Reply:
    sent: float  # seconds since the start of the test
    priority: str
    status: str
    latency: float

    @property
    def useful(self) -> bool:
        return self.status == "ok" and self.latency <= DEADLINE


async def run(limiter, rate: float, seconds: float, slow=None) -> tuple[list[Reply], list]:
    """`slow` is (from, until, factor), in seconds since the start."""
    server = Server(LIMITERS[limiter]())
    await server.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    begin = time.perf_counter()
    if slow:
        server.slow = (begin + slow[0], begin + slow[1], slow[2])
    sent: list[tuple[float, str]] = []
    replies: dict[int, Reply] = {}

    async def listen() -> None:
        async for line in reader:
            request, status = line.decode().split()
            when, priority = sent[int(request)]
            latency = time.perf_counter() - begin - when
            replies[int(request)] = Reply(when, priority, status, latency)

    listener = asyncio.create_task(listen())
    rng = random.Random(1)
    due = 0.0
    while due < seconds:
        while (wait := begin + due - time.perf_counter()) > 0:
            await asyncio.sleep(wait)
        priority = "critical" if rng.random() < CRITICAL_SHARE else "batch"
        writer.write(f"{len(sent)} {priority}\n".encode())
        sent.append((time.perf_counter() - begin, priority))
        due += rng.expovariate(rate)
    await asyncio.sleep(DEADLINE)
    listener.cancel()
    writer.close()
    server.stop()
    everything = [
        replies.get(i, Reply(when, priority, "late", float("inf")))
        for i, (when, priority) in enumerate(sent)
    ]
    return everything, [(when - begin, limit) for when, limit in server.limits]


@dataclass(frozen=True)
class Summary:
    goodput: float  # answers per second that arrived within the deadline
    p99: float | None  # latency of everything the server accepted and answered
    critical: float  # share of critical requests answered in time


def summarise(replies: list[Reply], start: float, end: float) -> Summary:
    window = [reply for reply in replies if start <= reply.sent < end]
    answered = [reply.latency for reply in window if reply.status == "ok"]
    critical = [reply.useful for reply in window if reply.priority == "critical"]
    return Summary(
        goodput=sum(reply.useful for reply in window) / (end - start),
        p99=quantiles(answered, n=100)[98] if len(answered) > 1 else None,
        critical=sum(critical) / len(critical),
    )
