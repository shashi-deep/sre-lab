import json
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from gate import AuditLog, budget_left, check, decide, main, request_override
from slodata import slo_data

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
POLICY = tomllib.loads((Path(__file__).parent / "policy.toml").read_text("utf-8"))
SPENT = {9: 0.018, 8: 0.006}
ASK = {"service": "checkout", "commit": "a1b2c3", "by": "dev-1", "approved_by": "lead-2"}
ASK |= {"reason": "tax rates change at midnight", "hours": 2}


@pytest.fixture
def log(tmp_path):
    return AuditLog(tmp_path / "audit.jsonl")


def run(log, commit="a1b2c3", now=NOW, incidents=SPENT, kind="feature"):
    return check(slo_data(now, incidents), POLICY, log, commit=commit, kind=kind, now=now)


def test_budget_arithmetic():
    days = [{"total": 1000, "errors": 0}, {"total": 1000, "errors": 1}]
    assert budget_left(days, 99.9) == pytest.approx(0.5)


def test_a_calm_hour_does_not_hide_a_spent_budget():
    decision = decide(slo_data(NOW, SPENT), POLICY, "feature", NOW)
    assert decision.action == "freeze"


def test_little_budget_slows_down():
    assert decide(slo_data(NOW, {9: 0.017}), POLICY, "feature", NOW).action == "slow"
    assert decide(slo_data(NOW), POLICY, "feature", NOW).action == "ship"


def test_no_deploy_into_a_running_incident():
    assert decide(slo_data(NOW, last_hour=0.03), POLICY, "feature", NOW).action == "freeze"


@pytest.mark.parametrize("kind", POLICY["fixes"])
def test_fixes_ship_during_a_freeze_even_without_metrics(kind):
    data = slo_data(NOW, SPENT)
    assert decide(data, POLICY, kind, NOW).action == "ship"
    assert decide(data, POLICY, kind, NOW + timedelta(hours=5)).action == "ship"


def test_fixes_are_not_slowed_down_when_little_budget_is_left():
    data = slo_data(NOW, {9: 0.017})
    assert decide(data, POLICY, "feature", NOW).action == "slow"
    assert decide(data, POLICY, "rollback", NOW).action == "ship"


@pytest.mark.parametrize("shift", [timedelta(minutes=31), timedelta(hours=-2)])
def test_old_or_future_data_fails_closed(shift):
    decision = decide(slo_data(NOW), POLICY, "feature", NOW + shift)
    assert decision.action == "freeze" and "proves nothing" in decision.reason


def test_missing_days_fail_closed():
    data = slo_data(NOW)
    del data["days"][5]
    decision = decide(data, POLICY, "feature", NOW)
    assert decision.action == "freeze" and "1 of 28 days" in decision.reason


def test_forecast_matches_the_day_the_gate_opens():
    promised = decide(slo_data(NOW, SPENT), POLICY, "feature", NOW).reason.split()[-1]
    for ahead in range(1, 40):
        later = NOW + timedelta(days=ahead)
        incidents = {ago + ahead: ratio for ago, ratio in SPENT.items()}
        if decide(slo_data(later, incidents), POLICY, "feature", later).action != "freeze":
            break
    assert str(later.date()) == promised


def test_override_covers_one_commit_until_it_expires(log):
    assert run(log).action == "freeze"
    request_override(log, POLICY, NOW, **ASK)
    allowed = run(log, now=NOW + timedelta(minutes=119))
    assert allowed.action == "ship" and allowed.override
    assert run(log, commit="d4e5f6").action == "freeze"
    assert run(log, now=NOW + timedelta(hours=2)).action == "freeze"


@pytest.mark.parametrize(
    "change", [{"approved_by": " DEV-1"}, {"reason": "urgent"}, {"hours": 25}, {"hours": 0}]
)
def test_weak_overrides_are_refused(log, change):
    with pytest.raises(ValueError):
        request_override(log, POLICY, NOW, **{**ASK, **change})
    assert log.entries() == []


def test_decisions_are_logged(log):
    run(log)
    request_override(log, POLICY, NOW, **ASK)
    run(log)
    kinds = [(entry["type"], entry.get("action")) for entry in log.entries()]
    assert kinds == [("decision", "freeze"), ("override", None), ("decision", "ship")]
    assert log.entries()[2]["override"] == log.entries()[1]["hash"]


def tamper(log, edit):
    lines = log.path.read_text("utf-8").splitlines()
    log.path.write_text("\n".join(edit(lines)) + "\n", "utf-8")


@pytest.mark.parametrize(
    "edit",
    [
        lambda lines: [lines[0].replace("a1b2c3", "ffffff"), *lines[1:]],
        lambda lines: [lines[0], lines[2]],
        lambda lines: lines[1:],
        lambda lines: [lines[1], lines[0], lines[2]],
        lambda lines: [*lines, "not json"],
        lambda lines: [*lines, "123"],
    ],
    ids=["edited", "middle removed", "start removed", "reordered", "not JSON", "not an entry"],
)
def test_a_changed_log_is_noticed_and_stops_deploys(log, edit):
    for _ in range(3):
        run(log)
    assert log.problem() is None
    tamper(log, edit)
    assert log.problem()
    assert run(log, incidents={}).action == "freeze"
    assert run(log, incidents={}, kind="rollback").action == "ship"


def test_a_cut_off_log_needs_the_saved_head(log):
    for _ in range(3):
        run(log)
    head = log.entries()[-1]["hash"]
    tamper(log, lambda lines: lines[:2])
    assert log.problem() is None
    assert "cut off" in log.problem(head)


def test_an_empty_saved_head_is_not_taken_as_no_head(log):
    """A deploy script with an unset variable passes an empty string."""
    run(log)
    assert log.problem("") is not None


def test_command_line_exit_codes(tmp_path, capsys):
    now = datetime.now(UTC)
    data = tmp_path / "slo.json"
    log = ["--log", str(tmp_path / "log.jsonl")]
    expected = {"ship": ({}, 0), "slow": ({9: 0.017}, 3), "freeze": (SPENT, 4)}
    for incidents, code in expected.values():
        data.write_text(json.dumps(slo_data(now, incidents)), "utf-8")
        assert main([*log, "check", str(data), "--commit", "a1b2c3"]) == code
    people = ["--by", "dev-1", "--approved-by", "lead-2", "--reason", ASK["reason"]]
    assert main([*log, "override", "checkout", "--commit", "a1b2c3", *people]) == 0
    assert main([*log, "check", str(data), "--commit", "a1b2c3"]) == 0
    capsys.readouterr()
    assert main([*log, "audit"]) == 0
    said = capsys.readouterr().out
    assert said.startswith("OK: 5 entries, head ")
    assert main([*log, "audit", "--head", said.split()[-1]]) == 0
    assert main([*log, "audit", "--head", "0" * 64]) == 1
