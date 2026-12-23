"""Retry storms, measured on real local connections."""

import asyncio
from concurrent.futures import ProcessPoolExecutor

from experiments import AFTER, STALL, STRATEGIES, USERS_PER_SECOND, one_request, outage, together
from services import Policy


def run_outage(name: str):
    return asyncio.run(outage(STRATEGIES[name]))


def main() -> None:
    print("=== 1. One user request while the database is down: attempts that reach it")
    for name, policies in STRATEGIES.items():
        print(f"{name:25} {asyncio.run(one_request(policies)):4}")

    print(f"\n=== 2. {USERS_PER_SECOND} users a second. The database freezes for {STALL} s,")
    print(f"       then is healthy again. The run continues for {AFTER} more seconds.")
    print(f"{'':25}{'attempts':>10}{'per user':>10}{'busiest':>10}{'users':>10}  recovered")
    print(f"{'':25}{'':>10}{'':>10}{'second':>10}{'failed':>10}  after")
    with ProcessPoolExecutor(4) as pool:
        for name, r in zip(STRATEGIES, pool.map(run_outage, STRATEGIES), strict=True):
            recovery = f"{r.recovery:.1f} s" if r.recovery is not None else "NOT IN TIME"
            print(
                f"{name:25}{r.attempts:10}{r.attempts / r.users:10.1f}{r.busiest_second:10}"
                f"{r.failed / r.users:10.0%}  {recovery}"
            )

    print("\n=== 3. 100 callers fail at the same instant: most retries within 50 ms")
    for name, jitter in (("backoff", False), ("backoff and jitter", True)):
        retries, peak = asyncio.run(together(Policy(backoff=0.2, jitter=jitter)))
        print(f"{name:25} {peak:4} of {retries}")


if __name__ == "__main__":
    main()
