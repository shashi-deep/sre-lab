"""One incident in detail, then the same comparison over 300 synthetic incidents."""

from statistics import median

from synthetic import make
from timeline import build, draft, duration

SEED = 46
INCIDENTS = 300


def compare(seeds) -> dict[str, dict[str, float]]:
    """Median error against the known truth, with raw timestamps and with repaired ones."""
    table = {}
    for name, repair in (("raw", False), ("repaired", True)):
        errors: dict[str, list[float]] = {"detect": [], "mitigate": [], "resolve": []}
        right = negative = 0
        for seed in seeds:
            records, truth = make(seed)
            found = build(records, repair)
            true = {
                "detect": truth.detected - truth.impact_start,
                "mitigate": truth.impact_end - truth.impact_start,
                "resolve": truth.resolved - truth.impact_start,
            }
            for measure, value in true.items():
                miss = getattr(found, f"time_to_{measure}") - value
                errors[measure].append(abs(miss.total_seconds()))
            right += found.trigger is not None and found.trigger.ref == truth.trigger
            negative += found.time_to_detect.total_seconds() < 0
        table[name] = {f"time to {m}, error (s)": median(v) for m, v in errors.items()}
        table[name] |= {
            "worst error in detect (s)": max(errors["detect"]),
            "right deploy suggested": right / len(seeds),
            "detected before it began": negative / len(seeds),
        }
    return table


def main() -> None:
    records, truth = make(SEED)
    print("=== 1. One incident. Raw timestamps, merged as they are:")
    raw = build(records, repair=False)
    interesting = ("firing", "cleared", "deploy", "rollback", "incident", "resolved")
    shown = [event for event in raw.events if event.kind in interesting or event.user]
    for event in shown[:16]:
        print(f"  {event.at:%H:%M:%S}  {event.source:10} {event.user or '-':10} {event.text}")
    print(f"  ... {len(raw.events)} events in total")
    print(f"  time to detect: {duration(raw.time_to_detect)}")
    print(f"  trigger: {raw.trigger.text if raw.trigger else 'none found'}")
    print(f"  truth: {duration(truth.detected - truth.impact_start)}, checkout v142")

    print("\n=== 2. The same records, repaired, as a postmortem draft\n")
    print(draft(build(records)))

    print(f"=== 3. {INCIDENTS} synthetic incidents: median error against the truth")
    table = compare(range(INCIDENTS))
    print(f"{'':28}{'raw':>10}{'repaired':>10}")
    for measure, raw_value in table["raw"].items():
        style = ".0f" if measure.endswith("(s)") else ".0%"
        print(f"{measure:28}{raw_value:>10{style}}{table['repaired'][measure]:>10{style}}")


if __name__ == "__main__":
    main()
