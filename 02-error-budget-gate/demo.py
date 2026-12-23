"""Compare the budget gate with a check of the current error rate, then override and audit it."""

import json
import tempfile
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from gate import AuditLog, check, decide, request_override
from slodata import slo_data

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
POLICY = tomllib.loads((Path(__file__).parent / "policy.toml").read_text("utf-8"))


def looks_healthy_now(data: dict) -> str:
    """The common check: is the error rate of the last hour under 1%?"""
    hour = data["last_hour"]
    return "ship" if hour["errors"] / hour["total"] < 0.01 else "freeze"


def situations() -> list[tuple[str, dict, str]]:
    stale = slo_data(NOW)
    stale["updated"] = (NOW - timedelta(hours=9)).isoformat()
    gap = slo_data(NOW)
    del gap["days"][20:23]
    spent = slo_data(NOW, {9: 0.018, 8: 0.006})
    return [
        ("quiet month", slo_data(NOW), "feature"),
        ("bad day 9 days ago, calm now", slo_data(NOW, {9: 0.017}), "feature"),
        ("two bad days, calm now", spent, "feature"),
        ("two bad days, security fix", spent, "security"),
        ("incident right now", slo_data(NOW, last_hour=0.03), "feature"),
        ("metrics stopped 9 hours ago", stale, "feature"),
        ("three days of metrics missing", gap, "feature"),
    ]


def main() -> None:
    print("=== 1. Two gates, same data")
    for name, data, kind in situations():
        decision = decide(data, POLICY, kind, NOW)
        print(f"{name:31} healthy-now: {looks_healthy_now(data):7} budget: {decision.action}")
        print(f"{'':31} {decision.reason}")

    with tempfile.TemporaryDirectory() as folder:
        log = AuditLog(Path(folder) / "audit.jsonl")

        def show(commit: str, now: datetime) -> None:
            spent = slo_data(now, {9: 0.018, 8: 0.006})
            decision = check(spent, POLICY, log, commit=commit, kind="feature", now=now)
            print(f"{commit} at {now:%H:%M}: {decision.action.upper()}: {decision.reason}")

        print("\n=== 2. An override: two people, one commit, a time limit")
        show("a1b2c3", NOW)
        ask = {"service": "checkout", "commit": "a1b2c3", "by": "dev-1", "hours": 2}
        ask["reason"] = "tax rates change at midnight"
        try:
            request_override(log, POLICY, NOW, approved_by="dev-1", **ask)
        except ValueError as error:
            print(f"dev-1 approves their own override: refused, {error}")
        request_override(log, POLICY, NOW, approved_by="lead-2", **ask)
        show("a1b2c3", NOW + timedelta(minutes=5))
        show("d4e5f6", NOW + timedelta(minutes=6))
        show("a1b2c3", NOW + timedelta(hours=3))

        print("\n=== 3. Changes to the log after it was written")
        head = log.entries()[-1]["hash"]
        original = log.path.read_text("utf-8")
        log.path.write_text(original.replace("lead-2", "lead-9"), "utf-8")
        print("approver replaced:  ", log.problem())
        lines = original.splitlines(keepends=True)
        log.path.write_text("".join(lines[:1]), "utf-8")
        print("last entries cut:   ", log.problem() or "not detected")
        print("  with a saved hash:", log.problem(head))
        log.path.write_text(original, "utf-8")
        print("restored:           ", log.problem(head) or "OK")
        print("last entry:", json.dumps(log.entries()[-1], indent=2))


if __name__ == "__main__":
    main()
