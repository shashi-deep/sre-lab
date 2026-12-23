"""Synthetic traffic, and an evaluator that follows Prometheus' rules minute by minute.

    python traffic.py -o rules/checkout.test.yml     write the promtool tests

The evaluator is checked against Prometheus itself: the promtool tests it writes say at which
minute each alert must start firing, and that it must not fire one minute earlier.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

from burnrate import Slo, load, minutes, summary

HERE = Path(__file__).parent
DAY = 1440
PER_MINUTE = 10_000
PLAIN = {"PlainLow": 0.001, "PlainHigh": 0.01}
PLAIN_FOR = 5


class Traffic:
    """Requests and errors per minute, kept as counters like a real service would."""

    def __init__(self, requests: list[float], errors: list[float]) -> None:
        self.requests = list(accumulate(requests, initial=0))
        self.errors = list(accumulate(errors, initial=0))

    def ratio(self, window: int, now: int) -> float:
        # rate(x[5m]) sees the samples in (now-5m, now]: five samples, so four minutes of change.
        first = max(0, now - window + 1)
        requests = self.requests[now] - self.requests[first]
        return (self.errors[now] - self.errors[first]) / requests if requests else 0.0

    def above(self, window: int, limit: float) -> list[bool]:
        return [self.ratio(window, now) > limit for now in range(len(self.requests))]


def burn_alerts(slo: Slo, traffic: Traffic) -> dict[str, list[bool]]:
    """Long window -> whether that alert fires at each minute."""
    firing = {}
    for alert in slo.alerts:
        limit = alert.burn * slo.budget
        long, short = (traffic.above(minutes(w), limit) for w in (alert.long, alert.short))
        firing[alert.long] = [a and b for a, b in zip(long, short, strict=True)]
    return firing


def plain_alert(traffic: Traffic, limit: float) -> list[bool]:
    firing, held = [], -1
    for bad in traffic.above(5, limit):
        held = held + 1 if bad else -1
        firing.append(held >= PLAIN_FOR)
    return firing


def either(*alerts: list[bool]) -> list[bool]:
    return [any(states) for states in zip(*alerts, strict=True)]


def starts(firing: list[bool]) -> list[int]:
    return [i for i, on in enumerate(firing) if on and (i == 0 or not firing[i - 1])]


def first_after(firing: list[bool], start: int, end: int) -> int | None:
    return next((i for i in range(start, min(end, len(firing))) if firing[i]), None)


# --- fixed scenarios, short enough to check with promtool -------------------------------


@dataclass(frozen=True)
class Scenario:
    name: str
    error_ratio: float
    lasts: int
    warmup: int = 3 * DAY + 60
    background: float = 0.0001

    def budget_used(self, slo: Slo) -> float:
        return self.error_ratio * self.lasts / (slo.budget * slo.window_days * DAY)

    def segments(self) -> list[tuple[int, float]]:
        """(minutes, error ratio) for quiet, incident, quiet."""
        after = (60, self.background)
        return [(self.warmup, self.background), (self.lasts, self.error_ratio), after]

    def traffic(self) -> Traffic:
        ratios = [ratio for length, ratio in self.segments() for _ in range(length)]
        return Traffic([PER_MINUTE] * len(ratios), [PER_MINUTE * ratio for ratio in ratios])

    def series(self, share_only: bool) -> str:
        """promtool notation: start+stepxN."""
        value, parts = 1_000_000, ["1000000"]
        for length, ratio in self.segments():
            step = round(PER_MINUTE * (ratio if share_only else 1 - ratio))
            parts.append(f"{value + step}+{step}x{length - 1}")
            value += step * length
        return " ".join(parts)


SCENARIOS = [
    Scenario("everything fails", 1.0, 30),
    Scenario("5% of requests fail", 0.05, 120),
    Scenario("0.8% fail", 0.008, 12 * 60),
    Scenario("0.3% fail, for two days", 0.003, 2 * DAY),
    Scenario("3% fail for 3 minutes, then fine", 0.03, 3),
]


def promtool_tests(slo: Slo) -> dict:
    tests = []
    for scenario in SCENARIOS:
        traffic = scenario.traffic()
        checks = []
        plain = {name: plain_alert(traffic, limit) for name, limit in PLAIN.items()}
        burn = burn_alerts(slo, traffic)
        length = len(traffic.requests)
        for name, firing in plain.items():
            for when in moments([firing], scenario.warmup, length):
                expected = [{"exp_labels": {"slo": slo.service}}] if firing[when] else []
                checks.append({"eval_time": f"{when}m", "alertname": name, "exp_alerts": expected})
        for when in moments(list(burn.values()), scenario.warmup, length):
            expected = [
                {
                    "exp_labels": {
                        "severity": alert.severity,
                        "slo": slo.service,
                        "window": alert.long,
                    },
                    "exp_annotations": {"summary": summary(slo, alert)},
                }
                for alert in slo.alerts
                if burn[alert.long][when]
            ]
            checks.append(
                {"eval_time": f"{when}m", "alertname": "ErrorBudgetBurn", "exp_alerts": expected}
            )
        tests.append(
            {
                "name": scenario.name,
                "interval": "1m",
                "input_series": [
                    {
                        "series": 'http_requests_total{job="checkout",code="200"}',
                        "values": scenario.series(share_only=False),
                    },
                    {
                        "series": 'http_requests_total{job="checkout",code="500"}',
                        "values": scenario.series(share_only=True),
                    },
                ],
                "alert_rule_test": checks,
            }
        )
    return {
        "rule_files": [f"{slo.service}.rules.yml", "plain.rules.yml"],
        # Without this, promtool picks a random order, and "plain" may read last minute's ratio.
        "group_eval_order": [f"slo-{slo.service}", "plain"],
        "evaluation_interval": "1m",
        "tests": tests,
    }


def moments(alerts: list[list[bool]], start: int, length: int) -> list[int]:
    """Minutes worth checking: when an alert starts or stops firing, and the one before each."""
    edges = {start}
    for firing in alerts:
        changes = [i for i in range(start, length) if firing[i] != firing[i - 1]]
        edges |= {minute for change in changes for minute in (change - 1, change)}
    return sorted(edges)


# --- whole synthetic months ---------------------------------------------------------------


@dataclass(frozen=True)
class Incident:
    name: str
    error_ratio: float
    lasts: int


INCIDENTS = [
    Incident("full outage, 20 min", 1.0, 20),
    Incident("5% errors, 90 min", 0.05, 90),
    Incident("0.8% errors, 12 h", 0.008, 12 * 60),
    Incident("0.25% errors, 5 days", 0.0025, 5 * DAY),
]


def poisson(rng: random.Random, mean: float) -> int:
    if mean > 30:
        return max(0, round(rng.gauss(mean, math.sqrt(mean))))
    limit, count, product = math.exp(-mean), 0, rng.random()
    while product > limit:
        count += 1
        product *= rng.random()
    return count


def month(seed: int, mean_rpm: float = 1100, incidents: bool = True):
    """30 days: day and night load, 0.02% background errors, 3 harmless blips a day.

    Returns the traffic and a list of (incident, first minute, first minute after it).
    """
    rng = random.Random(seed)
    length = 30 * DAY
    ratio = [0.0002] * length
    for _ in range(90):
        start, size = rng.randrange(length - 3), rng.uniform(0.01, 0.1)
        for minute in range(start, start + rng.randint(1, 3)):
            ratio[minute] = size
    placed = []
    if incidents:
        # One of each kind, in random order, with at least a day of quiet in between.
        order = rng.sample(INCIDENTS, len(INCIDENTS))
        slack = length - 3 * DAY - sum(i.lasts for i in order) - DAY * len(order)
        cuts = sorted(rng.randrange(slack) for _ in order)
        used = 3 * DAY
        for incident, cut in zip(order, cuts, strict=True):
            start = used + cut
            ratio[start : start + incident.lasts] = [incident.error_ratio] * incident.lasts
            placed.append((incident, start, start + incident.lasts))
            used += incident.lasts + DAY
    requests, errors = [], []
    for minute in range(length):
        load_factor = 1 - 0.8 * math.cos(2 * math.pi * minute / DAY)
        count = poisson(rng, mean_rpm * load_factor)
        requests.append(count)
        errors.append(min(count, poisson(rng, count * ratio[minute])))
    return Traffic(requests, errors), placed


def score(firing: list[bool], placed: list) -> tuple[dict[str, int | None], list[int]]:
    """Minutes to detect each incident, and when alerts started outside any incident."""
    found = {}
    for incident, start, end in placed:
        when = first_after(firing, start, end)
        found[incident.name] = None if when is None else when - start
    grace = 6 * 60  # an alert this soon after an incident still belongs to it
    false = [
        t for t in starts(firing) if not any(start <= t < end + grace for _, start, end in placed)
    ]
    return found, false


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    tests = promtool_tests(load(HERE / "slo.toml"))
    # JSON is also valid YAML, so promtool reads this as is.
    args.output.write_text(json.dumps(tests, indent=1) + "\n", "utf-8", newline="\n")


if __name__ == "__main__":
    main()
