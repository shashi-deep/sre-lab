"""Decide from SLO data whether a change may ship: ship, slow or freeze.

    python gate.py check DATA --commit SHA --kind feature
    python gate.py override SERVICE --commit SHA --by WHO --approved-by WHO --reason TEXT --hours 4
    python gate.py audit

Exit codes for `check`: 0 ship, 3 slow, 4 freeze. Every decision and override is appended to a
hash-chained log.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

EXIT = {"ship": 0, "slow": 3, "freeze": 4}
HERE = Path(__file__).parent


# --- the decision ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    override: str | None = None


def budget_left(days: list[dict], objective: float) -> float:
    """Share of the error budget still unspent. Negative when it is overspent."""
    allowed = sum(day["total"] for day in days) * (1 - objective / 100)
    return 1 - sum(day["errors"] for day in days) / allowed if allowed else 1.0


def window(data: dict, now: datetime) -> list[dict]:
    """The days of the SLO window. Raises if any is missing, because a gap proves nothing."""
    by_date = {day["date"]: day for day in data["days"]}
    wanted = [now.date() - timedelta(days=i) for i in range(data["window_days"])]
    missing = [str(day) for day in wanted if str(day) not in by_date]
    if missing:
        raise ValueError(f"{len(missing)} of {len(wanted)} days have no data, such as {missing[0]}")
    return [by_date[str(day)] for day in reversed(wanted)]


def freeze_ends(days: list[dict], objective: float, floor: float) -> date | None:
    """When enough bad days have left the window, if every new day looks like the median day."""
    ratio = median(day["errors"] / day["total"] if day["total"] else 0 for day in days)
    total = median(day["total"] for day in days)
    days, last = list(days), date.fromisoformat(days[-1]["date"])
    for ahead in range(1, len(days) + 1):
        days = days[1:] + [{"total": total, "errors": total * ratio}]
        if budget_left(days, objective) > floor:
            return last + timedelta(days=ahead)
    return None


def why_freeze(data: dict, policy: dict, now: datetime) -> tuple[str | None, float]:
    """The reason to freeze, or None, and the share of the budget that is left."""
    age = now - datetime.fromisoformat(data["updated"])
    if not timedelta(minutes=-1) <= age <= timedelta(minutes=policy["max_data_age_minutes"]):
        return f"the SLO data is from {data['updated']}, so it proves nothing", 0.0
    try:
        days = window(data, now)
    except ValueError as error:
        return str(error), 0.0
    objective, hour = data["objective"], data["last_hour"]
    left = budget_left(days, objective)
    burn = hour["errors"] / hour["total"] / (1 - objective / 100) if hour["total"] else 0.0
    if burn >= policy["freeze_burn"]:
        return f"the last hour is burning budget {burn:.0f} times too fast", left
    floor = policy["freeze_below_percent"] / 100
    if left <= floor:
        ends = freeze_ends(days, objective, floor) or "not within one window"
        return f"{1 - left:.0%} of the budget is spent; expected end of freeze: {ends}", left
    return None, left


def decide(data: dict, policy: dict, kind: str, now: datetime) -> Decision:
    reason, left = why_freeze(data, policy, now)
    if reason and kind in policy["fixes"]:
        return Decision("ship", f"{kind} change allowed during a freeze ({reason})")
    if reason:
        return Decision("freeze", reason)
    if left < policy["slow_below_percent"] / 100 and kind not in policy["fixes"]:
        return Decision("slow", f"{left:.0%} of the budget is left: canary first, one deploy a day")
    return Decision("ship", f"{left:.0%} of the budget is left")


# --- the audit log --------------------------------------------------------------------------


def digest(entry: dict) -> str:
    body = {key: value for key, value in entry.items() if key != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


class AuditLog:
    """One JSON object per line. Each holds the hash of the one before it."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text("utf-8").splitlines()]

    def append(self, **fields) -> dict:
        entries = self.entries()
        entry = {**fields, "prev": entries[-1]["hash"] if entries else ""}
        entry["hash"] = digest(entry)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry) + "\n")
        return entry

    def problem(self, head: str | None = None) -> str | None:
        """What is wrong with the log, or None. `head` is a hash that was saved elsewhere."""
        try:
            entries = self.entries()
        except ValueError:
            return "a line is not JSON"
        previous = ""
        for number, entry in enumerate(entries, 1):
            if not isinstance(entry, dict):
                return f"line {number} is not a log entry"
            if entry.get("prev") != previous:
                return f"line {number} does not follow line {number - 1}"
            if entry.get("hash") != digest(entry):
                return f"line {number} was changed after it was written"
            previous = entry["hash"]
        if head is not None and head not in {entry["hash"] for entry in entries}:
            return "the saved head is not in the log, so the end was cut off or rewritten"
        return None


def request_override(
    log: AuditLog, policy: dict, now: datetime, *, service, commit, by, approved_by, reason, hours
) -> dict:
    if by.strip().lower() == approved_by.strip().lower():
        raise ValueError("somebody else has to approve the override")
    if len(reason.split()) < 4:
        raise ValueError("the reason needs at least four words")
    if not 0 < hours <= policy["max_override_hours"]:
        raise ValueError(f"an override lasts at most {policy['max_override_hours']} hours")
    expires = (now + timedelta(hours=hours)).isoformat()
    names = {"service": service, "commit": commit, "by": by, "approved_by": approved_by}
    return log.append(
        time=now.isoformat(), type="override", **names, reason=reason, expires=expires
    )


def find_override(log: AuditLog, service: str, commit: str, now: datetime) -> dict | None:
    for entry in reversed(log.entries()):
        if (
            entry["type"] == "override"
            and (entry["service"], entry["commit"]) == (service, commit)
            and now < datetime.fromisoformat(entry["expires"])
        ):
            return entry
    return None


def check(
    data: dict, policy: dict, log: AuditLog, *, commit: str, kind: str, now: datetime
) -> Decision:
    """decide(), then apply an override if there is one, and write the result to the log."""
    broken = log.problem()
    if broken:
        reason = f"the audit log cannot be trusted: {broken}"
        if kind in policy["fixes"]:
            return Decision("ship", f"{kind} change allowed, not logged ({reason})")
        return Decision("freeze", reason)
    decision = decide(data, policy, kind, now)
    if decision.action != "ship":
        entry = find_override(log, data["service"], commit, now)
        if entry:
            reason = f"override by {entry['by']}, approved by {entry['approved_by']}"
            reason += f": {entry['reason']} (was {decision.action}: {decision.reason})"
            decision = Decision("ship", reason, entry["hash"])
    log.append(
        time=now.isoformat(),
        type="decision",
        service=data["service"],
        commit=commit,
        kind=kind,
        action=decision.action,
        reason=decision.reason,
        override=decision.override,
    )
    return decision


# --- command line ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--policy", type=Path, default=HERE / "policy.toml")
    parser.add_argument("--log", type=Path, default=Path("deploy-audit.jsonl"))
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("check")
    sub.add_argument("data", type=Path)
    sub.add_argument("--commit", required=True)
    sub.add_argument("--kind", default="feature")
    sub = commands.add_parser("override")
    sub.add_argument("service")
    for name in ("--commit", "--by", "--approved-by", "--reason"):
        sub.add_argument(name, required=True)
    sub.add_argument("--hours", type=float, default=4)
    sub = commands.add_parser("audit")
    sub.add_argument("--head", help="a hash saved earlier, to notice a shortened log")
    args = parser.parse_args(argv)

    policy = tomllib.loads(args.policy.read_text("utf-8"))
    log, now = AuditLog(args.log), datetime.now(UTC)
    if args.command == "check":
        data = json.loads(args.data.read_text("utf-8"))
        decision = check(data, policy, log, commit=args.commit, kind=args.kind, now=now)
        print(f"{decision.action.upper()}: {decision.reason}")
        return EXIT[decision.action]
    if args.command == "audit":
        problem = log.problem(args.head)
        if problem:
            print(f"BROKEN: {problem}")
            return 1
        entries = log.entries()
        print(f"OK: {len(entries)} entries, head {entries[-1]['hash'] if entries else 'none'}")
        return 0
    broken = log.problem()
    if broken:
        print(f"refused: the audit log cannot be trusted: {broken}", file=sys.stderr)
        return 1
    fields = ("service", "commit", "by", "approved_by", "reason", "hours")
    try:
        entry = request_override(log, policy, now, **{f: getattr(args, f) for f in fields})
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    print(f"override {entry['hash'][:12]} for {args.commit} until {entry['expires']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
