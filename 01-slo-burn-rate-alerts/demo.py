"""Detection time and false alarms: burn-rate alerts against a plain threshold."""

from pathlib import Path
from statistics import median

from burnrate import load
from traffic import (
    DAY,
    INCIDENTS,
    PLAIN,
    SCENARIOS,
    burn_alerts,
    either,
    first_after,
    month,
    plain_alert,
    score,
)

SEEDS = range(20)


def after(value: int | None) -> str:
    if value is None:
        return "never"
    if value < 60:
        return f"{value} min"
    return f"{value // 60} h {value % 60:02} min"


def strategies(slo, traffic) -> dict[str, list[bool]]:
    burn = burn_alerts(slo, traffic)
    pages = [burn[a.long] for a in slo.alerts if a.severity == "page"]
    tickets = [burn[a.long] for a in slo.alerts if a.severity == "ticket"]
    return {
        "> 0.1% for 5m": plain_alert(traffic, PLAIN["PlainLow"]),
        "> 1% for 5m": plain_alert(traffic, PLAIN["PlainHigh"]),
        "burn: page": either(*pages),
        "burn: ticket": either(*tickets),
    }


def row(cells: list[str]) -> None:
    print(f"{cells[0]:34}" + "".join(f"{cell:>15}" for cell in cells[1:]))


def detection(slo) -> None:
    print("=== 1. Time until each alert fires (steady traffic, one problem at a time)")
    for i, scenario in enumerate(SCENARIOS):
        traffic = scenario.traffic()
        fired = strategies(slo, traffic)
        if i == 0:
            row(["", "budget used", *fired])
        cells = [scenario.name, f"{scenario.budget_used(slo):.1%}"]
        for firing in fired.values():
            when = first_after(firing, scenario.warmup, len(firing))
            cells.append(after(None if when is None else when - scenario.warmup))
        row(cells)


def months(slo) -> None:
    print(f"\n=== 2. {len(SEEDS)} synthetic months, each with 90 harmless blips and 4 incidents")
    times: dict[str, dict[str, list]] = {}
    false: dict[str, int] = {}
    echoes = 0
    for seed in SEEDS:
        traffic, placed = month(seed)
        for name, firing in strategies(slo, traffic).items():
            found, wrong = score(firing, placed)
            false[name] = false.get(name, 0) + len(wrong)
            if name == "burn: ticket":
                echoes += sum(
                    any(0 <= start - end < 3 * DAY for _, _, end in placed) for start in wrong
                )
            for incident, when in found.items():
                times.setdefault(incident, {}).setdefault(name, []).append(when)
    row(["", *false])
    row(["false alarms per month", *(f"{count / len(SEEDS):.1f}" for count in false.values())])
    for incident in INCIDENTS:
        cells = [incident.name]
        for whens in times[incident.name].values():
            hits = [when for when in whens if when is not None]
            typical = f"{after(round(median(hits)))}" if hits else "never"
            cells.append(typical if len(hits) in (0, len(SEEDS)) else f"{len(hits)}/{len(whens)}")
        row(cells)
    print("(median time to detect; n/20 means it was only caught in that many months)")
    print(f"{echoes} of {false['burn: ticket']} false tickets came within 3 days after an incident")


def quiet_service(slo) -> None:
    print("\n=== 3. Where burn-rate alerts are weak: about 5 requests a minute, no incidents")
    false: dict[str, int] = {}
    for seed in SEEDS:
        traffic, placed = month(seed, mean_rpm=5, incidents=False)
        for name, firing in strategies(slo, traffic).items():
            false[name] = false.get(name, 0) + len(score(firing, placed)[1])
    row(["", *false])
    row(["false alarms per month", *(f"{count / len(SEEDS):.1f}" for count in false.values())])


def main() -> None:
    slo = load(Path(__file__).parent / "slo.toml")
    detection(slo)
    months(slo)
    quiet_service(slo)


if __name__ == "__main__":
    main()
