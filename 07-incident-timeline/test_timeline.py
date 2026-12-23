from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from demo import compare
from synthetic import make
from timeline import Offset, build, clock_offsets, draft, duration, impact, load, read_events

HERE = Path(__file__).parent
SEED = 46
START = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)


@pytest.fixture
def records():
    return deepcopy(make(SEED)[0])


def test_wrong_clocks_break_the_raw_timeline_and_not_the_repaired_one(records):
    truth = make(SEED)[1]
    raw, fixed = build(records, repair=False), build(records)
    assert raw.time_to_detect < timedelta(0)
    assert raw.trigger.ref != truth.trigger
    assert fixed.trigger.ref == truth.trigger
    assert abs(fixed.time_to_detect - (truth.detected - truth.impact_start)).total_seconds() < 60


def test_accuracy_over_many_incidents():
    table = compare(range(100))
    repaired, raw = table["repaired"], table["raw"]
    assert repaired["right deploy suggested"] > 0.95 > raw["right deploy suggested"]
    assert repaired["time to resolve, error (s)"] < 30 < raw["time to resolve, error (s)"]
    assert repaired["detected before it began"] == 0


def chat(ref: str, seconds: float) -> dict:
    at = (START + timedelta(seconds=seconds)).isoformat()
    return {"id": f"m-{ref}-{seconds}", "at": at, "user": "deploy-bot", "text": "x", "ref": ref}


def test_a_late_bot_message_is_not_mistaken_for_clock_skew():
    deploys = [
        {"id": str(i), "service": "s", "kind": "deploy", "version": "v1", "at": START.isoformat()}
        for i in range(3)
    ]
    messages = [chat("deploy:0", 121), chat("deploy:1", 200), chat("deploy:2", 190)]
    events = read_events({"alerts": [], "deploys": deploys, "chat": messages})
    assert clock_offsets(events)["deploys"] == Offset(121.0, 3)


def test_repeats_are_counted_once(records):
    events = build(records).events
    refs = [event.ref for event in events]
    assert len(refs) == len(set(refs))
    firing = [event for event in events if event.kind == "firing"]
    assert len(firing) == 1 and firing[0].count > 1
    assert not [event for event in events if event.user.endswith("-bot")]


def test_a_message_that_the_export_contains_twice_was_sent_once(records):
    note = next(m for m in records["chat"] if m["text"].startswith("!note"))
    records["chat"].insert(0, note)
    line = next(line for line in draft(build(records)).splitlines() if "should have" in line)
    assert "times" not in line


def test_unknown_offset_is_reported(records):
    for message in records["chat"]:
        message.pop("ref", None)
    assert "deploys: UNKNOWN" in draft(build(records))


def test_no_names_in_the_draft(records):
    text = draft(build(records)).lower()
    assert "responder 1" in text
    assert not any(f" {name} " in text or f"{name}:" in text for name in ("ana", "ben", "chi"))


def test_blame_is_flagged(records):
    assert "## Wording to change before sharing" in draft(build(records))
    for message in records["chat"]:
        message["text"] = message["text"].replace("should have", "will have")
    assert "## Wording to change before sharing" not in draft(build(records))


def test_one_bad_sample_is_not_an_incident():
    ratios = [0, 0.5, 0, 0.5, 0.5, 0, 0.5, 0.5, 0, 0]
    samples = [(START + timedelta(minutes=i), ratio) for i, ratio in enumerate(ratios)]
    start, end = impact(samples, 0.01)
    assert (start.minute, end.minute) == (3, 8)
    with pytest.raises(ValueError, match="no impact"):
        impact(samples[:3], 0.01)
    with pytest.raises(ValueError, match="still above"):
        impact(samples[:5], 0.01)


def test_a_time_without_a_zone_is_refused(records):
    records["deploys"][0]["at"] = "2026-11-03T10:00:00"
    with pytest.raises(ValueError, match="no time zone"):
        build(records)


def test_no_recent_deploy_means_no_suggestion(records):
    records["deploys"] = []
    records["chat"] = [m for m in records["chat"] if not m.get("ref", "").startswith("deploy")]
    incident = build(records)
    assert incident.trigger is None
    assert "No deploy finished in the hour" in draft(incident)


def test_durations():
    assert duration(timedelta(seconds=-64)) == "-1 min 04 s"
    assert duration(timedelta(seconds=3725)) == "1 h 2 min 05 s"


def test_committed_example_is_up_to_date():
    folder = HERE / "example"
    assert load(folder) == make(SEED)[0]
    assert (folder / "postmortem-draft.md").read_text("utf-8") == draft(build(load(folder)))
