"""A TCP proxy that injects network faults into the response.

    python chaosproxy.py --listen 9000 --to 127.0.0.1:8000 --fault dribble

The request passes through unchanged. Only the server-to-client direction is delayed or cut.
"""

from __future__ import annotations

import argparse
import asyncio
import socket
import struct
import sys
import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class Fault:
    about: str
    delay: float = 0  # seconds to wait before passing on each block of data
    chunk: int = 0  # forward this many bytes at a time
    gap: float = 0  # seconds between chunks
    cut_after: int | None = None  # stop after this many bytes
    cut_with: str = "close"  # "close" ends normally (FIN), "reset" sends a RST
    hold_open: float = 0  # seconds to keep the connection open after the server has closed it
    first: int | None = None  # break only this many connections, then behave


FAULTS = {
    "none": Fault("pass everything through"),
    "latency": Fault("300 ms before the response", delay=0.3),
    "stall": Fault("30 s before the response", delay=30),
    "reset": Fault("first connection reset, no reply", cut_after=0, cut_with="reset", first=1),
    "reset-midway": Fault(
        "first connection reset after 1000 bytes", cut_after=1000, cut_with="reset", first=1
    ),
    "cut": Fault("every response ends after 1000 bytes", cut_after=1000),
    "slow-close": Fault("full response, but closed 30 s late", hold_open=30),
    "partial": Fault("100 bytes at a time, 5 ms apart", chunk=100, gap=0.005),
    "dribble": Fault("20 bytes every 200 ms", chunk=20, gap=0.2),
}


def abort_with_reset(writer: asyncio.StreamWriter) -> None:
    # Lingering for zero seconds makes close() send a RST instead of a FIN.
    layout = "hh" if sys.platform == "win32" else "ii"
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack(layout, 1, 0))
    writer.transport.abort()


class Proxy:
    """Runs in its own thread: `with Proxy(target_port, FAULTS["cut"]) as proxy: proxy.port`."""

    def __init__(self, target: tuple[str, int], fault: Fault, port: int = 0) -> None:
        self.target, self.fault, self.port = target, fault, port
        self.connections = 0
        # Not the Windows default loop: that one shuts the socket down first, so no RST is sent.
        self.loop = asyncio.SelectorEventLoop()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self) -> Proxy:
        self.thread.start()
        if not self.ready.wait(5):
            raise RuntimeError("the proxy did not start")
        return self

    def __exit__(self, *exc) -> None:
        self.loop.call_soon_threadsafe(self.stopping.set)
        self.thread.join(5)

    def run(self) -> None:
        self.loop.run_until_complete(self.serve())
        self.loop.close()

    async def serve(self) -> None:
        self.stopping = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        server = await asyncio.start_server(self.accept, "127.0.0.1", self.port)
        self.port = server.sockets[0].getsockname()[1]
        self.ready.set()
        await self.stopping.wait()
        server.close()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def accept(self, reader, writer) -> None:
        task = asyncio.current_task()
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        self.connections += 1
        broken = self.fault.first is None or self.connections <= self.fault.first
        fault = self.fault if broken else FAULTS["none"]
        up_writer = None
        try:
            up_reader, up_writer = await asyncio.open_connection(*self.target)
            requests = asyncio.create_task(self.forward(reader, up_writer))
            await self.respond(up_reader, writer, fault)
            requests.cancel()
        except OSError:
            pass  # one side went away, which is normal here
        finally:
            for side in (writer, up_writer):
                if side:
                    side.transport.abort() if side.is_closing() else side.close()

    async def forward(self, reader, writer) -> None:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        writer.write_eof()  # some servers answer only after the client has finished sending

    async def respond(self, reader, writer, fault: Fault) -> None:
        sent = 0
        while data := await reader.read(65536):
            await asyncio.sleep(fault.delay)
            step = fault.chunk or len(data)
            for start in range(0, len(data), step):
                block = data[start : start + step]
                if fault.cut_after is not None:
                    block = block[: fault.cut_after - sent]
                writer.write(block)
                await writer.drain()
                sent += len(block)
                if sent == fault.cut_after:
                    if fault.cut_with == "reset":
                        await asyncio.sleep(0.05)  # let the client read what was sent first
                        abort_with_reset(writer)
                    return
                await asyncio.sleep(fault.gap)
        await asyncio.sleep(fault.hold_open)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--listen", type=int, required=True, help="local port")
    parser.add_argument("--to", required=True, help="host:port of the real server")
    parser.add_argument("--fault", choices=FAULTS, default="none")
    args = parser.parse_args()
    host, port = args.to.rsplit(":", 1)
    with Proxy((host, int(port)), FAULTS[args.fault], args.listen) as proxy:
        print(f"127.0.0.1:{proxy.port} -> {args.to}: {proxy.fault.about}")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
