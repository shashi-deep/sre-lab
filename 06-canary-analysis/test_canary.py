import random
from itertools import combinations
from math import comb

import pytest
from canary import Sample, judge, main, more_often, slower
from simulate import BAD, GOOD, fail_rates, peek, sample


def test_fisher_matches_exact_counting():
    samples = [
        (1, 40, 6, 50),
        (0, 30, 0, 30),
        (9, 40, 2, 35),
        (40, 40, 3, 35),
        (900, 2000, 2, 1500),
    ]
    for bad_base, base, bad_canary, canary in samples:
        bad = bad_base + bad_canary
        ways = sum(
            comb(canary, k) * comb(base, bad - k) for k in range(bad_canary, min(bad, canary) + 1)
        )
        expected = ways / comb(base + canary, bad)
        assert more_often(bad_base, base, bad_canary, canary) == pytest.approx(expected)


def test_fisher_when_everything_or_nothing_fails():
    assert more_often(0, 100, 0, 100) == pytest.approx(1)
    assert more_often(100, 100, 100, 100) == pytest.approx(1)
    assert more_often(0, 100, 100, 100) < 1e-50


def test_a_canary_with_far_fewer_errors_passes():
    """The chance of zero errors here is below the smallest float."""
    assert more_often(1000, 2000, 0, 2000) == pytest.approx(1)
    rng = random.Random(1)
    old, new = sample(rng, GOOD, 20_000), sample(rng, GOOD, 20_000)
    fast = Sample([value / 10 for value in new.latencies], new.requests, new.errors)
    assert judge(old, fast).passed


def test_mann_whitney_is_close_to_the_exact_answer():
    values = [3.1, 4.7, 5.0, 6.2, 7.7, 8.1, 9.4, 9.9, 11.0, 12.5, 13.1, 15.8, 16.0, 17.3]
    canary = [5.0, 8.1, 9.9, 12.5, 15.8, 16.0, 17.3]
    baseline = [value for value in values if value not in canary]
    observed = sum(values.index(value) for value in canary)
    splits = list(combinations(range(len(values)), len(canary)))
    exact = sum(sum(split) >= observed for split in splits) / len(splits)
    assert slower(baseline, canary) == pytest.approx(exact, abs=0.01)


def test_mann_whitney_with_ties():
    assert slower([5.0] * 300, [5.0] * 300) == 1.0
    assert slower([1.0, 2.0] * 100, [1.0, 2.0] * 100) == pytest.approx(0.5, abs=0.02)
    assert slower([1.0, 2.0] * 100, [2.0, 2.0] * 100) < 1e-6


def test_a_faster_canary_passes():
    rng = random.Random(1)
    fast = Sample([value / 2 for value in sample(rng, GOOD, 1000).latencies], 1000, 0)
    assert judge(sample(rng, GOOD, 1000), fast).passed


@pytest.mark.parametrize(
    "release, reason", list(zip(BAD[:3], ["latency", "slow requests", "errors"], strict=True))
)
def test_each_check_finds_its_own_problem(release, reason):
    rng = random.Random(3)
    verdict = judge(sample(rng, GOOD, 5000), sample(rng, release, 5000))
    assert reason in [check.name for check in verdict.failed]


def test_too_little_data_is_refused():
    rng = random.Random(1)
    with pytest.raises(ValueError, match="at least 200"):
        judge(sample(rng, GOOD, 1000), sample(rng, GOOD, 150))


def test_a_canary_where_everything_fails():
    rng = random.Random(1)
    assert not judge(sample(rng, GOOD, 300), Sample([], 300, 300)).passed


def test_false_alarm_and_miss_rates():
    good, bad = fail_rates(GOOD, 500, 400), fail_rates(BAD[0], 500, 100)
    assert good["statistics"] <= 0.025
    assert good["average +10%"] > 0.2
    assert bad["statistics"] > 0.9


def test_sharing_alpha_between_looks_keeps_false_alarms_down():
    looks = peek(GOOD, 300)
    alarms = {plan: sum(look is not None for look in found) for plan, found in looks.items()}
    assert alarms["10 looks sharing the 1%"] <= 6
    assert alarms["10 looks at 1% each"] > alarms["10 looks sharing the 1%"]


def test_command_line(tmp_path, monkeypatch, capsys):
    rng = random.Random(2)
    paths = []
    for name, release in (("baseline", GOOD), ("canary", BAD[0])):
        data = sample(rng, release, 1000)
        rows = [f"{value:.3f},1" for value in data.latencies] + ["0,0"] * data.errors
        paths.append(tmp_path / f"{name}.csv")
        paths[-1].write_text("\n".join(rows) + "\n", "utf-8")
    monkeypatch.setattr("sys.argv", ["canary.py", str(paths[0]), str(paths[1])])
    assert main() == 1
    assert "FAIL latency" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["canary.py", str(paths[0]), str(paths[0])])
    assert main() == 0


def test_an_unknown_ok_value_is_refused(tmp_path, monkeypatch, capsys):
    """Read as failures, these rows would leave nothing to compare, and the canary would pass."""
    path = tmp_path / "data.csv"
    path.write_text("100,true\n" * 300, "utf-8")
    monkeypatch.setattr("sys.argv", ["canary.py", str(path), str(path)])
    assert main() == 1
    assert "ok must be 1 or 0" in capsys.readouterr().err
