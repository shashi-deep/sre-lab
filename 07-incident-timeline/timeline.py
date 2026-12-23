"""Build an incident timeline and a blameless postmortem draft from exported records.

    python timeline.py FOLDER [-o draft.md]

FOLDER holds metrics.json, alerts.json, deploys.json and chat.json. Each system stamps events
with its own clock. The chat clock is the reference, because bots repeat alerts and deploys
there: an event that appears twice shows how far apart two clocks are.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

SOURCES = ("metrics", "alerts", "deploys", "chat")
LOOK_BACK = timedelta(minutes=60)  # an older deploy is not suggested as the trigger
BLAME = re.compile(r"\b(fault|blame|careless|stupid|should have|broke it|forgot)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Event:
    at: datetime
    source: str  # monitoring, deploys or chat
    kind: str  # firing, cleared, deploy, rollback, incident, note, resolved or message
    text: str
    ref: str  # the same event has the same ref in every system
    user: str = ""
    count: int = 1


@dataclass(frozen=True)
class Offset:
    """Add `seconds` to a source's timestamps to get chat time."""

    seconds: float = 0.0
    pairs: int = 0


@dataclass(frozen=True)
class Incident:
    service: str
    events: list[Event]
    offsets: dict[str, Offset]
    peak: float
    impact_start: datetime
    impact_end: datetime
    detected: Event
    resolved: datetime
    trigger: Event | None

    @property
    def time_to_detect(self) -> timedelta:
        return self.detected.at - self.impact_start

    @property
    def time_to_mitigate(self) -> timedelta:
        return self.impact_end - self.impact_start

    @property
    def time_to_resolve(self) -> timedelta:
        return self.resolved - self.impact_start


# --- reading --------------------------------------------------------------------------------


def when(text: str) -> datetime:
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"{text!r} has no time zone, so its real time is unknown")
    return parsed.astimezone(UTC)


def read_events(records: dict) -> list[Event]:
    events = []
    for alert in records["alerts"]:
        text = f"alert {alert['name']} {alert['status']}"
        ref = f"alert:{alert['id']}:{alert['status']}"
        events.append(Event(when(alert["at"]), "monitoring", alert["status"], text, ref))
    for deploy in records["deploys"]:
        text = f"{deploy['kind']} of {deploy['service']} {deploy['version']} finished"
        ref = f"deploy:{deploy['id']}"
        events.append(Event(when(deploy["at"]), "deploys", deploy["kind"], text, ref))
    for message in records["chat"]:
        command = re.fullmatch(r"!(incident|note|resolved)\b\s*(.*)", message["text"], re.DOTALL)
        kind, text = command.groups() if command else ("message", message["text"])
        ref = message.get("ref", message["id"])
        events.append(Event(when(message["at"]), "chat", kind, text, ref, message["user"]))
    return events


# --- repairing ------------------------------------------------------------------------------


def clock_offsets(events: list[Event]) -> dict[str, Offset]:
    """Compare events that a bot repeated in chat.

    A chat copy can only be late, never early, so the smallest difference is the best estimate.
    An average would count slow deliveries as clock skew.
    """
    first: dict[tuple[str, str], datetime] = {}
    for event in events:
        key = (event.ref, event.source)
        first[key] = min(event.at, first.get(key, event.at))
    offsets = {"chat": Offset()}
    for source in ("monitoring", "deploys"):
        gaps = [
            (first[ref, "chat"] - at).total_seconds()
            for (ref, origin), at in first.items()
            if origin == source and (ref, "chat") in first
        ]
        offsets[source] = Offset(min(gaps, default=0.0), len(gaps))
    return offsets


def without_repeats(events: list[Event]) -> list[Event]:
    """Merge re-sent notifications, and drop chat copies of events that the source also reports."""
    originals = {event.ref for event in events if event.source != "chat"}
    merged: dict[str, Event] = {}
    # Identical records are one message that the export contains twice, so they count once.
    for event in dict.fromkeys(events):
        if event.source == "chat" and event.ref in originals:
            continue
        seen = merged.get(event.ref)
        merged[event.ref] = replace(seen, count=seen.count + 1) if seen else event
    return list(merged.values())


# --- measuring ------------------------------------------------------------------------------


def impact(samples: list[tuple[datetime, float]], limit: float) -> tuple[datetime, datetime]:
    """From the first of two bad samples in a row to the first good one after the last bad pair."""
    bad = [ratio > limit for _, ratio in samples]
    pairs = [i for i in range(len(bad) - 1) if bad[i] and bad[i + 1]]
    if not pairs:
        raise ValueError("the error rate never stayed above the limit, so there was no impact")
    if pairs[-1] + 2 == len(samples):
        raise ValueError("the error rate is still above the limit at the end of the data")
    return samples[pairs[0]][0], samples[pairs[-1] + 2][0]


def build(records: dict, repair: bool = True) -> Incident:
    """With repair=False, merge the raw timestamps as they are, for comparison."""
    events = read_events(records)
    offsets = clock_offsets(events)
    if not repair:
        offsets = dict.fromkeys(offsets, Offset())
    events = [
        replace(event, at=event.at + timedelta(seconds=offsets[event.source].seconds))
        for event in events
    ]
    events.sort(key=lambda event: event.at)
    if repair:
        events = without_repeats(events)

    metrics = records["metrics"]
    late = timedelta(seconds=offsets["monitoring"].seconds)
    samples = [(when(at) + late, ratio) for at, ratio in metrics["samples"]]
    start, end = impact(samples, metrics["limit"])
    detected = next((e for e in events if e.kind in ("firing", "incident")), None)
    resolved = next((e for e in events if e.kind == "resolved"), None)
    if detected is None or resolved is None:
        raise ValueError("need an alert or an !incident message, and a !resolved message")
    before = [e for e in events if e.kind == "deploy" and start - LOOK_BACK <= e.at <= start]
    return Incident(
        service=metrics["service"],
        events=events,
        offsets=offsets,
        peak=max(ratio for _, ratio in samples),
        impact_start=start,
        impact_end=end,
        detected=detected,
        resolved=resolved.at,
        trigger=before[-1] if before else None,
    )


# --- writing --------------------------------------------------------------------------------


def duration(value: timedelta) -> str:
    seconds = round(value.total_seconds())
    sign, seconds = ("-", -seconds) if seconds < 0 else ("", seconds)
    hours, rest = divmod(seconds, 3600)
    parts = [f"{hours} h"] if hours else []
    return sign + " ".join([*parts, f"{rest // 60} min", f"{rest % 60:02} s"])


def without_names(events: list[Event]) -> list[Event]:
    """Replace people with roles. A postmortem is about the system, not about who typed what."""
    people = {e.user: None for e in events if e.user and not e.user.endswith("-bot")}
    roles = {name: f"responder {number}" for number, name in enumerate(people, 1)}
    names = "|".join(re.escape(name) for name in sorted(roles, key=len, reverse=True))
    pattern = re.compile(rf"@?\b({names})\b", re.IGNORECASE) if roles else None
    lower = {name.lower(): role for name, role in roles.items()}

    def clean(text: str) -> str:
        return pattern.sub(lambda m: lower[m[1].lower()], text) if pattern else text

    return [replace(e, user=roles.get(e.user, e.user), text=clean(e.text)) for e in events]


def questions(incident: Incident) -> list[str]:
    asked = []
    if incident.detected.source == "chat":
        asked.append("A person noticed before any alert did. What would have alerted sooner?")
    if incident.time_to_mitigate > 2 * incident.time_to_detect:
        asked.append("Most of the impact came after detection. What slowed the mitigation down?")
    if incident.trigger:
        asked.append("If the change was the trigger, what let it reach every user at once?")
    asked.append("What went well, and where were we lucky?")
    return asked


def draft(incident: Incident) -> str:
    clock = f"{incident.impact_start:%H:%M:%S} to {incident.impact_end:%H:%M:%S} UTC"
    events = without_names(incident.events)
    shown = [event for event in events if event.kind != "message"]
    out = [
        f"# Postmortem draft: {incident.service}, {incident.impact_start:%Y-%m-%d}",
        "",
        "Built from records. The numbers are computed; the explanations are for people to write.",
        "",
        f"Errors were above the limit from {clock}, with a peak of {incident.peak:.0%}.",
        "",
        "| Measure | Value | From the start of impact until |",
        "| --- | --- | --- |",
        f"| Time to detect | {duration(incident.time_to_detect)} | the first alert or report |",
        f"| Time to mitigate | {duration(incident.time_to_mitigate)} | errors under the limit |",
        f"| Time to resolve | {duration(incident.time_to_resolve)} | someone wrote `!resolved` |",
        "",
        "## Timeline",
        "",
        "Times are UTC on the chat clock.",
        "",
        "| Time | After start | Event |",
        "| --- | --- | --- |",
    ]
    marks = [
        (incident.impact_start, "**errors go above the limit**"),
        (incident.impact_end, "**errors are back under the limit**"),
    ]
    for event in shown:
        who = f"{event.user}: " if event.user else ""
        times = f" (sent {event.count} times)" if event.count > 1 else ""
        marks.append((event.at, f"{who}{event.text}{times}".replace("|", "\\|")))
    for at, text in sorted(marks):
        out.append(f"| {at:%H:%M:%S} | {duration(at - incident.impact_start)} | {text} |")
    out += ["", "## Possible trigger, to be confirmed", ""]
    if incident.trigger:
        gap = duration(incident.impact_start - incident.trigger.at)
        out.append(f"{incident.trigger.text}, {gap} before errors rose. Close in time is a lead,")
        out.append("not a proof.")
    else:
        out.append("No deploy finished in the hour before errors rose.")
    out += ["", "## Questions for the review", ""]
    out += [f"- {question}" for question in questions(incident)]
    to_reword = [event for event in shown if BLAME.search(event.text)]
    if to_reword:
        out += ["", "## Wording to change before sharing", ""]
        out += [f"- {event.at:%H:%M:%S} {event.text}" for event in to_reword]
    out += ["", "## Clock corrections", ""]
    for source in ("monitoring", "deploys"):
        offset = incident.offsets[source]
        note = f"from {offset.pairs} events also seen in chat"
        out.append(
            f"- {source}: {offset.seconds:+.0f} s, {note}"
            if offset.pairs
            else f"- {source}: UNKNOWN, no event was also seen in chat. Check this order by hand."
        )
    return "\n".join(out) + "\n"


def load(folder: Path) -> dict:
    return {name: json.loads((folder / f"{name}.json").read_text("utf-8")) for name in SOURCES}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    try:
        text = draft(build(load(args.folder)))
    except (OSError, KeyError, ValueError) as error:
        print(f"cannot build a timeline: {error!r}", file=sys.stderr)
        return 1
    if args.output:
        args.output.write_text(text, "utf-8", newline="\n")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
