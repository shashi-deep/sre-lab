"""Overload a server with and without load shedding."""

import asyncio
from concurrent.futures import ProcessPoolExecutor

from loadtest import CAPACITY, DEADLINE, LIMITERS, run, summarise

LOADS = [0.5, 1.0, 2.0, 3.0]
SLOW = (3, 8, 4)  # from second 3 to 8 the work takes 4 times as long


def overload(name: str, load: float):
    replies, _ = asyncio.run(run(name, CAPACITY * load, seconds=8))
    return summarise(replies, 4, 8)


def slow_backend(name: str):
    replies, limits = asyncio.run(run(name, CAPACITY * 0.75, seconds=13, slow=SLOW))
    typical = [sorted(v for t, v in limits if a < t < b) for a, b in ((2, 3), (6, 8))]
    return (
        summarise(replies, 5, 8),
        summarise(replies, 10, 13),
        [values[len(values) // 2] if values else None for values in typical],
    )


def main() -> None:
    names = list(LIMITERS)
    with ProcessPoolExecutor(4) as pool:
        jobs = {(n, load): pool.submit(overload, n, load) for load in LOADS for n in names}
        slow = {n: pool.submit(slow_backend, n) for n in names}

        print(f"Capacity {CAPACITY:.0f}/s. An answer counts only within {DEADLINE * 1000:.0f} ms.")
        print("\n=== 1. Useful answers per second (p99 latency), after 4 s at each load")
        print(f"{'':23}" + "".join(f"{f'{CAPACITY * load:.0f}/s':>18}" for load in LOADS))
        for name in names:
            cells = []
            for load in LOADS:
                result = jobs[name, load].result()
                p99 = f"{result.p99 * 1000:.0f} ms" if result.p99 else "none"
                cells.append(f"{f'{result.goodput:.0f} ({p99})':>18}")
            print(f"{name:23}" + "".join(cells))

        print("\n=== 2. Critical requests answered in time (they are 25% of the traffic)")
        for name in names:
            cells = [f"{jobs[name, load].result().critical:>18.0%}" for load in LOADS]
            print(f"{name:23}" + "".join(cells))

        print(f"\n=== 3. {CAPACITY * 0.75:.0f}/s, and the work gets {SLOW[2]} times slower for 5 s")
        print(f"       (capacity drops to {CAPACITY / SLOW[2]:.0f}/s, then returns)")
        print(f"{'':23}{'useful while slow':>20}{'useful after':>15}{'limit before, during':>23}")
        for name in names:
            during, after, limits = slow[name].result()
            shown = ", ".join("none" if v in (None, float("inf")) else f"{v:.0f}" for v in limits)
            print(f"{name:23}{during.goodput:>18.0f}/s{after.goodput:>13.0f}/s{shown:>23}")


if __name__ == "__main__":
    main()
