"""Synthetic releases with a known truth, to count a judge's false alarms and misses."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass

from canary import Sample, average_check, judge


@dataclass(frozen=True)
class Release:
    name: str
    slowdown: float = 1.0  # every request takes this many times longer
    tail_share: float = 0.0  # this share of requests ...
    tail_factor: float = 1.0  # ... takes this many times longer
    error_rate: float = 0.005


GOOD = Release("no change")
BAD = [
    Release("everything 20% slower", slowdown=1.2),
    Release("3% of requests 5x slower", tail_share=0.03, tail_factor=5),
    Release("errors 0.5% -> 2%", error_rate=0.02),
    Release("everything 5% slower", slowdown=1.05),
]


def sample(rng: random.Random, release: Release, requests: int) -> Sample:
    """Log-normal latency, median 100 ms: many quick requests and a long tail."""
    errors = sum(rng.random() < release.error_rate for _ in range(requests))
    latencies = []
    for _ in range(requests - errors):
        value = rng.lognormvariate(4.605, 0.6) * release.slowdown
        if rng.random() < release.tail_share:
            value *= release.tail_factor
        latencies.append(value)
    return Sample(latencies, requests, errors)


JUDGES: dict[str, Callable[[Sample, Sample], bool]] = {
    "average +10%": average_check,
    "same, errors +1 pt": lambda baseline, canary: average_check(baseline, canary, 0.01),
    "statistics": lambda baseline, canary: judge(baseline, canary).passed,
}


def fail_rates(release: Release, requests: int, trials: int, seed: int = 1) -> dict[str, float]:
    """How often each judge fails this release."""
    rng = random.Random(f"{seed} {release.name} {requests}")
    fails = dict.fromkeys(JUDGES, 0)
    for _ in range(trials):
        baseline, canary = sample(rng, GOOD, requests), sample(rng, release, requests)
        for name, passes in JUDGES.items():
            fails[name] += not passes(baseline, canary)
    return {name: count / trials for name, count in fails.items()}


LOOKS, BATCH = 10, 200
PLANS: dict[str, Callable[[int], float]] = {  # look number -> alpha for that look
    "one look at the end": lambda look: 0.01 if look == LOOKS else 0,
    "10 looks at 1% each": lambda look: 0.01,
    "10 looks sharing the 1%": lambda look: 0.01 / LOOKS,
}


def peek(release: Release, trials: int, seed: int = 1) -> dict[str, list[int | None]]:
    """Judge again after every batch and stop at the first failure.

    Returns, for every plan and trial, the look that failed the canary, or None if it passed.
    """
    rng = random.Random(f"{seed} {release.name} peeking")
    stopped: dict[str, list[int | None]] = {name: [None] * trials for name in PLANS}
    for trial in range(trials):
        baseline, canary = Sample([], 0, 0), Sample([], 0, 0)
        for look in range(1, LOOKS + 1):
            baseline = join(baseline, sample(rng, GOOD, BATCH))
            canary = join(canary, sample(rng, release, BATCH))
            # p-values do not depend on alpha, so judge once and compare with every plan.
            checks = judge(baseline, canary).checks
            lowest = min(check.p_value for check in checks)
            for name, alpha in PLANS.items():
                if stopped[name][trial] is None and lowest < alpha(look) / len(checks):
                    stopped[name][trial] = look
    return stopped


def join(a: Sample, b: Sample) -> Sample:
    return Sample(a.latencies + b.latencies, a.requests + b.requests, a.errors + b.errors)
