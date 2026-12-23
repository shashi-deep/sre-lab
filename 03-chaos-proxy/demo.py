"""Every client against every fault."""

from concurrent.futures import ThreadPoolExecutor

from chaosproxy import FAULTS
from clients import CLIENTS
from matrix import GIVE_UP, attempt, origin


def main() -> None:
    print("Faults:")
    for name, fault in FAULTS.items():
        print(f"  {name:13} {fault.about}")
    with origin() as address, ThreadPoolExecutor(12) as pool:
        jobs = {
            (client, fault): pool.submit(attempt, client, address, fault)
            for client in CLIENTS
            for fault in FAULTS
        }
        results = {key: job.result() for key, job in jobs.items()}

    print("\n" + " " * 19 + "".join(f"{name:>13}" for name in FAULTS))
    for client in CLIENTS:
        cells = []
        for fault in FAULTS:
            outcome = results[client, fault]
            word = {"wrong": "WRONG DATA", "hung": "HUNG"}.get(outcome.kind, outcome.kind)
            cells.append(f"{word:>13}")
        print(f"{client.__name__:19}" + "".join(cells))
    print(f"\nHUNG means still waiting after {GIVE_UP} s. error means it failed and said so.")

    print("\nWrong data without an error:")
    for (client, fault), outcome in results.items():
        if outcome.kind == "wrong":
            print(f"  {client.__name__} / {fault}: returned {outcome.detail}")
    print("\nHow the errors look, and how long they took:")
    for client in CLIENTS[-4:]:
        for fault in FAULTS:
            outcome = results[client, fault]
            if outcome.kind == "error":
                print(f"  {client.__name__} / {fault}: {outcome.detail} in {outcome.seconds:.1f} s")


if __name__ == "__main__":
    main()
