"""Generate incidents with a known truth, and record them the way real systems would: with wrong
clocks, repeated notifications, late bot messages and a deploy tool in another time zone.

    python synthetic.py SEED FOLDER     write one incident as JSON files
"""

from __future__ import annotations

import json
import random
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

DEPLOY_ZONE = timezone(timedelta(hours=2))
PEOPLE = ["ana", "ben", "chi"]


@dataclass(frozen=True)
class Truth:
    impact_start: datetime
    impact_end: datetime
    detected: datetime
    resolved: datetime
    trigger: str  # ref of the deploy that caused it


def make(seed: int) -> tuple[dict, Truth]:
    rng = random.Random(seed)
    monitoring_skew = timedelta(seconds=rng.randint(-240, 240))
    deploy_skew = timedelta(seconds=rng.randint(-360, 360))

    def later(at: datetime, low: float, high: float) -> datetime:
        return at + timedelta(seconds=round(rng.uniform(low, high)))

    first_deploy = datetime(2026, 11, 3, 10, 0, tzinfo=UTC) + timedelta(minutes=rng.randint(0, 600))
    trigger = later(first_deploy, 20 * 60, 50 * 60)
    start = later(trigger, 30, 300)
    unrelated = later(start, 30, 300)
    alert = later(start, 120, 480)
    report = later(start, 60, 720)
    rollback = later(max(alert, report), 300, 1200)
    end = later(rollback, 20, 120)
    cleared = later(end, 120, 300)
    resolved = later(cleared, 1200, 5400)

    chat: list[tuple[datetime, str, str, str | None]] = []

    def bot(user: str, at: datetime, text: str, ref: str) -> None:
        # Usually a second or two late, sometimes a minute.
        delay = rng.uniform(20, 90) if rng.random() < 0.25 else rng.uniform(0.5, 3)
        chat.append((at + timedelta(seconds=delay), user, text, ref))

    deploys = []
    for number, (at, service, kind, version) in enumerate(
        [
            (first_deploy, "search", "deploy", "v88"),
            (trigger, "checkout", "deploy", "v142"),
            (unrelated, "emails", "deploy", "v17"),
            (rollback, "checkout", "rollback", "v141"),
        ],
        1,
    ):
        stamp = (at + deploy_skew).astimezone(DEPLOY_ZONE).isoformat()
        record = {"id": f"d{number}", "service": service, "kind": kind, "version": version}
        deploys.append({**record, "at": stamp})
        bot("deploy-bot", at, f"{kind} of {service} {version} finished", f"deploy:d{number}")

    alerts = []
    for status, at in [("firing", alert), ("cleared", cleared)]:
        repeats = (
            range(0, int((cleared - alert).total_seconds()), 300) if status == "firing" else [0]
        )
        for wait in repeats:
            sent = at + timedelta(seconds=wait)
            stamp = (sent + monitoring_skew).isoformat()
            alerts.append({"id": "a1", "name": "HighErrorRate", "status": status, "at": stamp})
            bot("alert-bot", sent, f"HighErrorRate {status}", f"alert:a1:{status}")

    ana, ben, chi = rng.sample(PEOPLE, 3)
    people = [
        (later(start, -900, -600), ana, "lunch at one?"),
        (report, ana, "!incident customers cannot pay"),
        (later(report, 20, 60), ben, "looking"),
        (later(report, 90, 200), chi, f"!note {ben} should have checked the payment errors first"),
        (rollback - timedelta(seconds=60), ben, "!note rolling back checkout to v141"),
        (resolved, ana, "!resolved fix is in v143, with a test"),
    ]
    chat += [(at, user, text, None) for at, user, text in people]
    messages = []
    for number, (at, user, text, ref) in enumerate(sorted(chat, key=lambda row: row[0]), 1):
        message = {"id": f"m{number}", "at": at.isoformat(timespec="milliseconds")}
        message |= {"user": user, "text": text} | ({"ref": ref} if ref else {})
        messages.append(message)
        if rng.random() < 0.15:
            messages.append(message)  # the export contains some messages twice

    samples = []
    at = first_deploy
    while at < cleared + timedelta(minutes=5):
        bad = start <= at < end
        ratio = rng.uniform(0.08, 0.5) if bad else rng.uniform(0.0, 0.004)
        samples.append([(at + monitoring_skew).isoformat(), round(ratio, 4)])
        at += timedelta(seconds=30)
    metrics = {"service": "checkout", "limit": 0.01, "samples": samples}
    records = {"metrics": metrics, "alerts": alerts, "deploys": deploys, "chat": messages}
    return records, Truth(start, end, min(alert, report), resolved, "deploy:d2")


def main() -> None:
    seed, folder = int(sys.argv[1]), Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    for name, record in make(seed)[0].items():
        text = json.dumps(record, indent=1) + "\n"
        (folder / f"{name}.json").write_text(text, "utf-8", newline="\n")


if __name__ == "__main__":
    main()
