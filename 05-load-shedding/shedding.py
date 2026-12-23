"""A TCP server with fixed capacity, and three ways to decide what it accepts.

Protocol: "<id> critical" or "<id> batch" in, "<id> ok" or "<id> shed" out.
"""

from __future__ import annotations

import asyncio
import heapq
import time
from collections.abc import Callable


class NoLimit:
    """Accept everything. This is what a server does if nobody thinks about it."""

    limit = float("inf")

    def __init__(self) -> None:
        self.in_flight = 0

    def admit(self, priority: str) -> bool:
        return True

    def finished(self, latency: float) -> None:
        pass


class FixedLimit(NoLimit):
    def __init__(self, limit: float) -> None:
        super().__init__()
        self.limit = limit

    def admit(self, priority: str) -> bool:
        return self.in_flight < self.limit


class AdaptiveLimit(FixedLimit):
    """Additive increase, multiplicative decrease, steered by the latency we measure.

    Every 100 ms: if any request took longer than the target, cut the limit by 20%. If all were
    fast and the limit was in the way, raise it by one.
    """

    WINDOW = 0.1

    def __init__(
        self, target: float, start: float = 10, clock: Callable[[], float] = time.perf_counter
    ) -> None:
        super().__init__(start)
        self.target, self.clock = target, clock
        self.window_ends = clock() + self.WINDOW
        self.slowest = 0.0
        self.was_full = False

    def admit(self, priority: str) -> bool:
        admitted = super().admit(priority)
        self.was_full |= not admitted
        return admitted

    def finished(self, latency: float) -> None:
        self.slowest = max(self.slowest, latency)
        if self.clock() < self.window_ends:
            return
        if self.slowest > self.target:
            self.limit = max(1, self.limit * 0.8)
        elif self.was_full:
            self.limit += 1
        self.window_ends = self.clock() + self.WINDOW
        self.slowest, self.was_full = 0.0, False


class PriorityLimit(AdaptiveLimit):
    """Batch work may fill only half of the limit, so there is always room for critical work."""

    BATCH_SHARE = 0.5

    def admit(self, priority: str) -> bool:
        if priority == "batch" and self.in_flight >= self.limit * self.BATCH_SHARE:
            self.was_full = True
            return False
        return super().admit(priority)


class Server:
    """Ten workers, 50 ms of simulated work per request: 200 requests a second at best.

    Accepted requests wait in one line. The server does not know when a client has given up.
    """

    WORKERS, WORK = 10, 0.05

    def __init__(self, limiter: NoLimit) -> None:
        self.limiter = limiter
        self.free_at = [0.0] * self.WORKERS
        self.slow = (0.0, 0.0, 1.0)  # from, until, how many times slower the work is
        self.limits: list[tuple[float, float]] = []
        self.tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def serve(self, reader, writer) -> None:
        async for line in reader:
            request, priority = line.decode().split()
            if not self.limiter.admit(priority):
                writer.write(f"{request} shed\n".encode())
                continue
            self.limiter.in_flight += 1
            task = asyncio.create_task(self.work(request, writer))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def work(self, request: str, writer) -> None:
        arrived = time.perf_counter()
        start = max(arrived, heapq.heappop(self.free_at))
        begin, end, factor = self.slow
        done = start + self.WORK * (factor if begin <= start < end else 1)
        heapq.heappush(self.free_at, done)
        while (wait := done - time.perf_counter()) > 0:
            await asyncio.sleep(wait)
        self.limiter.in_flight -= 1
        self.limiter.finished(time.perf_counter() - arrived)
        self.limits.append((time.perf_counter(), self.limiter.limit))
        writer.write(f"{request} ok\n".encode())

    def stop(self) -> None:
        self.server.close()
        for task in self.tasks:
            task.cancel()
