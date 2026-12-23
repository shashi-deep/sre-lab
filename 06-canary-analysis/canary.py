"""Judge a canary against a baseline: is it slower, is its tail worse, does it fail more?

    python canary.py baseline.csv canary.csv      rows are "latency_ms,ok" with ok 1 or 0

Exit code 0 means pass and 1 means fail. Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from math import exp, lgamma, sqrt
from pathlib import Path
from statistics import NormalDist

ALPHA = 0.01  # chance of failing a good canary, shared by the three checks
MIN_REQUESTS = 200
TAIL = 0.95  # "slow" means slower than 95% of all requests in the comparison


@dataclass(frozen=True)
class Sample:
    latencies: list[float]  # milliseconds, successful requests only
    requests: int
    errors: int


@dataclass(frozen=True)
class Check:
    name: str
    p_value: float
    detail: str


@dataclass(frozen=True)
class Verdict:
    passed: bool
    failed: list[Check]
    checks: list[Check]


def ranks(values: list[float]) -> tuple[list[float], float]:
    """Rank of each value (ties share their average rank), and the tie term for the variance."""
    order = sorted(range(len(values)), key=values.__getitem__)
    result, ties, i = [0.0] * len(values), 0, 0
    while i < len(order):
        j = i
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        for k in range(i, j):
            result[order[k]] = (i + j + 1) / 2
        ties += (j - i) ** 3 - (j - i)
        i = j
    return result, ties


def slower(baseline: list[float], canary: list[float]) -> float:
    """One-sided Mann-Whitney U test (normal approximation). Small means the canary is slower."""
    n, m = len(baseline), len(canary)
    total = n + m
    rank, ties = ranks(baseline + canary)
    u = sum(rank[n:]) - m * (m + 1) / 2
    variance = n * m / 12 * (total + 1 - ties / (total * (total - 1)))
    if variance <= 0:
        return 1.0
    return 1 - NormalDist().cdf((u - n * m / 2 - 0.5) / sqrt(variance))


def more_often(bad_base: int, base: int, bad_canary: int, canary: int) -> float:
    """One-sided Fisher exact test. Small means the canary has a higher share of bad requests."""
    bad, total = bad_base + bad_canary, base + canary

    def log_comb(n: int, k: int) -> float:
        return lgamma(n + 1) - lgamma(k + 1) - lgamma(n - k + 1)

    # The chance of exactly k bad requests on the canary side. Step from there, away from the most
    # likely count, so that the terms only shrink. In the other direction the first one can be too
    # small for a float, and the sum would end at zero before it reaches the large ones.
    k = bad_canary
    chance = exp(log_comb(canary, k) + log_comb(base, bad - k) - log_comb(total, bad))
    if k * total < bad * canary:
        fewer = 0.0
        while chance > 0:
            chance *= k * (base - bad + k) / ((canary - k + 1) * (bad - k + 1))
            fewer += chance
            k -= 1
        return 1 - fewer
    p_value = 0.0
    while chance > 0:
        p_value += chance
        chance *= (canary - k) * (bad - k) / ((k + 1) * (base - bad + k + 1))
        k += 1
    return min(1.0, p_value)


def judge(baseline: Sample, canary: Sample, alpha: float = ALPHA) -> Verdict:
    if min(baseline.requests, canary.requests) < MIN_REQUESTS:
        raise ValueError(f"need at least {MIN_REQUESTS} requests on each side to say anything")
    pooled = sorted(baseline.latencies + canary.latencies)
    limit = pooled[int(TAIL * len(pooled))] if pooled else 0
    tail_base = sum(value > limit for value in baseline.latencies)
    tail_canary = sum(value > limit for value in canary.latencies)
    sizes = len(baseline.latencies), len(canary.latencies)
    checks = [
        Check(
            "latency",
            slower(baseline.latencies, canary.latencies) if all(sizes) else 1.0,
            "the whole distribution moved up",
        ),
        Check(
            "slow requests",
            more_often(tail_base, sizes[0], tail_canary, sizes[1]) if all(sizes) else 1.0,
            f"over {limit:.0f} ms: baseline {tail_base}, canary {tail_canary}",
        ),
        Check(
            "errors",
            more_often(baseline.errors, baseline.requests, canary.errors, canary.requests),
            f"baseline {baseline.errors}/{baseline.requests}, "
            f"canary {canary.errors}/{canary.requests}",
        ),
    ]
    # Three checks are three chances of a false alarm, so each gets a third of the allowance.
    failed = [check for check in checks if check.p_value < alpha / len(checks)]
    return Verdict(not failed, failed, checks)


def average_check(baseline: Sample, canary: Sample, extra_errors: float | None = None) -> bool:
    """The common shortcut: fail if average latency or the error rate is over 10% worse.

    With `extra_errors`, allow that many more errors instead, as a share of requests.
    """
    average = [sum(s.latencies) / len(s.latencies) for s in (baseline, canary)]
    errors = [s.errors / s.requests for s in (baseline, canary)]
    allowed = errors[0] * 1.1 if extra_errors is None else errors[0] + extra_errors
    return average[1] <= average[0] * 1.1 and errors[1] <= allowed


def read(path: Path) -> Sample:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = [(float(latency), ok.strip()) for latency, ok in csv.reader(handle)]
    if unknown := {ok for _, ok in rows} - {"0", "1"}:
        raise ValueError(f"{path}: ok must be 1 or 0, not {min(unknown)!r}")
    good = [latency for latency, ok in rows if ok == "1"]
    return Sample(good, len(rows), len(rows) - len(good))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("baseline", type=Path)
    parser.add_argument("canary", type=Path)
    parser.add_argument("--alpha", type=float, default=ALPHA)
    args = parser.parse_args()
    try:
        verdict = judge(read(args.baseline), read(args.canary), args.alpha)
    except ValueError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    for check in verdict.checks:
        mark = "FAIL" if check in verdict.failed else "ok"
        print(f"{mark:5}{check.name:15} p={check.p_value:.4f}  {check.detail}")
    print("PASS" if verdict.passed else "FAIL")
    return 0 if verdict.passed else 1


if __name__ == "__main__":
    sys.exit(main())
