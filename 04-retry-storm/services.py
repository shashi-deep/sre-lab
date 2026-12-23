"""Three service layers and a database, talking over real TCP connections on this machine.

    user -> web -> app -> data -> database

The protocol is one line per message: "<id>" as the request, "<id> ok" or "<id> failed" as the
reply. A connection carries many requests at once, like HTTP/2.
"""

from __future__ import annotations

import asyncio
import itertools
import random
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    attempts: int = 4
    backoff: float = 0.0  # seconds before the first retry; doubles each time
    jitter: bool = False  # wait a random time between 0 and the backoff
    budget: float | None = None  # retries allowed per request, such as 0.1
    breaker: bool = False


class Breaker:
    """Opens after 5 failures in a row. After half a second it lets one call through as a test."""

    def __init__(self, failures: int = 5, cooldown: float = 0.5) -> None:
        self.limit, self.cooldown = failures, cooldown
        self.failures, self.retry_at = 0, 0.0

    def allow(self) -> bool:
        if self.failures < self.limit:
            return True
        now = time.perf_counter()
        if now < self.retry_at:
            return False
        self.retry_at = now + self.cooldown  # other calls are refused until then
        return True

    def record(self, ok: bool) -> None:
        self.failures = 0 if ok else self.failures + 1
        if self.failures == self.limit:
            self.retry_at = time.perf_counter() + self.cooldown


class Client:
    """Calls one downstream service, with a timeout per attempt and the given retry policy."""

    BURST = 10  # retries the budget can save up

    def __init__(self, policy: Policy, timeout: float, rng: random.Random) -> None:
        self.policy, self.timeout, self.rng = policy, timeout, rng
        self.breaker = Breaker() if policy.breaker else None
        self.tokens = float(self.BURST)
        self.ids = itertools.count()
        self.waiting: dict[int, asyncio.Future] = {}

    async def connect(self, port: int) -> None:
        reader, self.writer = await asyncio.open_connection("127.0.0.1", port)
        self.listener = asyncio.create_task(self.listen(reader))

    async def listen(self, reader: asyncio.StreamReader) -> None:
        async for line in reader:
            request, _, status = line.decode().strip().partition(" ")
            future = self.waiting.pop(int(request), None)
            if future and not future.done():  # otherwise the caller has stopped waiting
                future.set_result(status == "ok")

    async def once(self) -> bool:
        request = next(self.ids)
        future = self.waiting[request] = asyncio.get_running_loop().create_future()
        self.writer.write(b"%d\n" % request)
        try:
            return await asyncio.wait_for(future, self.timeout)
        except TimeoutError:
            self.waiting.pop(request, None)
            return False

    async def call(self) -> bool:
        policy = self.policy
        if policy.budget is not None:
            self.tokens = min(self.BURST, self.tokens + policy.budget)
        for attempt in range(policy.attempts):
            if self.breaker and not self.breaker.allow():
                return False
            ok = await self.once()
            if self.breaker:
                self.breaker.record(ok)
            if ok:
                return True
            if attempt + 1 == policy.attempts:
                break
            if policy.budget is not None:
                if self.tokens < 1:
                    break
                self.tokens -= 1
            pause = policy.backoff * 2**attempt
            await asyncio.sleep(self.rng.uniform(0, pause) if policy.jitter else pause)
        return False


class Service:
    """Listens on a port and answers every request with the result of handle()."""

    async def start(self) -> None:
        self.tasks: set[asyncio.Task] = set()
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def serve(self, reader, writer) -> None:
        async for line in reader:
            task = asyncio.create_task(self.reply(line.strip(), writer))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def reply(self, request: bytes, writer) -> None:
        ok = await self.handle()
        writer.write(request + (b" ok\n" if ok else b" failed\n"))

    async def handle(self) -> bool:
        raise NotImplementedError


class Layer(Service):
    def __init__(self, client: Client) -> None:
        self.client = client

    async def handle(self) -> bool:
        return await self.client.call()


class Database(Service):
    """Serves one request at a time, in order, at a fixed rate.

    It cannot tell that a caller has given up, so it does that work too.
    """

    def __init__(self, per_second: float) -> None:
        self.cost = 1 / per_second
        self.arrivals: list[float] = []
        self.failing = False  # answer every request with an error, at once
        self.stalled_until = 0.0  # accept requests but do no work until this time
        self.free_at = 0.0

    async def handle(self) -> bool:
        now = time.perf_counter()
        self.arrivals.append(now)
        if self.failing:
            return False
        start = max(self.free_at, self.stalled_until, now)
        self.free_at = start + self.cost
        while (wait := start + self.cost - time.perf_counter()) > 0:
            await asyncio.sleep(wait)
        return True


# Each layer waits long enough for the four attempts of the layer below it.
TIMEOUTS = {"data": 0.2, "app": 1.5, "web": 7.0}


class Stack:
    """`async with Stack(database, policies) as web:` gives a client for the top layer."""

    def __init__(self, database: Database, policies: dict[str, Policy], seed: int = 1) -> None:
        self.database, self.policies = database, policies
        self.rng = random.Random(seed)

    async def __aenter__(self) -> Client:
        await self.database.start()
        self.running: list[Service] = [self.database]
        self.clients: list[Client] = []
        port = self.database.port
        for name in ("data", "app", "web"):
            client = Client(self.policies[name], TIMEOUTS[name], self.rng)
            await client.connect(port)
            layer = Layer(client)
            await layer.start()
            self.running.append(layer)
            self.clients.append(client)
            port = layer.port
        user = Client(Policy(attempts=1), timeout=1.0, rng=self.rng)
        await user.connect(port)
        self.clients.append(user)
        return user

    async def __aexit__(self, *exc) -> None:
        for client in self.clients:
            client.listener.cancel()
            client.writer.close()
        for service in self.running:
            service.server.close()
            for task in service.tasks:
                task.cancel()
