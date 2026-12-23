"""Count the false alarms and misses of each judge over simulated releases with a known truth."""

from concurrent.futures import ProcessPoolExecutor
from statistics import median

from simulate import BAD, BATCH, GOOD, JUDGES, LOOKS, PLANS, fail_rates, peek

TRIALS = 1000
SIZES = [500, 2000]
PEEK_SEEDS = range(4)
PEEK_TRIALS = 500


def main() -> None:
    with ProcessPoolExecutor(4) as pool:
        jobs = {
            (release, size): pool.submit(fail_rates, release, size, TRIALS)
            for size in SIZES
            for release in [GOOD, *BAD]
        }
        good = [pool.submit(peek, GOOD, PEEK_TRIALS, seed) for seed in PEEK_SEEDS]
        bad = pool.submit(peek, BAD[0], PEEK_TRIALS)

        print(f"=== 1. Share of {TRIALS} simulated canaries that each judge failed")
        for size in SIZES:
            print(f"\n{f'{size} requests each side':27}" + "".join(f"{j:>21}" for j in JUDGES))
            for release in [GOOD, *BAD]:
                rates = jobs[release, size].result()
                label = "false alarms" if release is GOOD else "caught"
                cells = "".join(f"{rate:>21.1%}" for rate in rates.values())
                print(f"{release.name:27}{cells}  {label}")

        print(f"\n=== 2. Judging after every {BATCH} requests, up to {LOOKS} times")
        print(f"{'':27}{'false alarms':>21}{'20% slower: caught':>21}{'after (median)':>21}")
        for plan in PLANS:
            looks = [look for job in good for look in job.result()[plan]]
            alarms = sum(look is not None for look in looks) / len(looks)
            caught = [look for look in bad.result()[plan] if look is not None]
            requests = f"{median(caught) * BATCH:.0f} requests"
            print(f"{plan:27}{alarms:>21.1%}{len(caught) / PEEK_TRIALS:>21.1%}{requests:>21}")


if __name__ == "__main__":
    main()
