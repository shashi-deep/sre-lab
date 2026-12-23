import json
from dataclasses import replace
from pathlib import Path

import pytest
from burnrate import load, minutes, render
from traffic import (
    DAY,
    SCENARIOS,
    Traffic,
    burn_alerts,
    month,
    plain_alert,
    promtool_tests,
    score,
    starts,
)

HERE = Path(__file__).parent
SLO = load(HERE / "slo.toml")


def slo_file(tmp_path, **changes):
    text = (HERE / "slo.toml").read_text("utf-8")
    for old, new in changes.items():
        assert old in text
        text = text.replace(old, new)
    path = tmp_path / "slo.toml"
    path.write_text(text, "utf-8")
    return path


def test_burn_rates_match_the_sre_workbook_table():
    assert [(a.long, a.short, a.burn) for a in SLO.alerts] == [
        ("1h", "5m", 14.4),
        ("6h", "30m", 6),
        ("3d", "6h", 1),
    ]


def test_burn_rate_follows_the_slo_window(tmp_path):
    path = slo_file(tmp_path, **{"window_days = 30": "window_days = 28"})
    assert load(path).alerts[0].burn == 13.44


def test_an_alert_that_could_never_fire_is_refused(tmp_path):
    with pytest.raises(ValueError, match="cannot fire"):
        load(slo_file(tmp_path, **{"objective = 99.9 ": "objective = 90 "}))


@pytest.mark.parametrize("bad", ["5", "0m", "5s", "m5", ""])
def test_bad_durations_are_refused(bad):
    with pytest.raises(ValueError):
        minutes(bad)


def test_committed_files_are_up_to_date():
    assert (HERE / "rules/checkout.rules.yml").read_text("utf-8") == render(SLO)
    assert json.loads((HERE / "rules/checkout.test.yml").read_text("utf-8")) == promtool_tests(SLO)


def test_a_blip_pages_the_plain_alert_but_not_the_burn_alert():
    blip = SCENARIOS[-1].traffic()
    assert any(plain_alert(blip, 0.001))
    assert not any(any(firing) for firing in burn_alerts(SLO, blip).values())


def test_a_slow_burn_opens_a_ticket_and_does_not_page():
    slow = SCENARIOS[3].traffic()
    firing = burn_alerts(SLO, slow)
    assert any(firing["3d"])
    assert not any(firing["1h"]) and not any(firing["6h"])
    assert not any(plain_alert(slow, 0.01))


def test_the_short_window_ends_the_page_soon_after_recovery():
    outage = SCENARIOS[0]
    over = outage.warmup + outage.lasts
    firing = burn_alerts(SLO, outage.traffic())["1h"]
    assert firing[over]
    assert not any(firing[over + 5 :])
    one_window = replace(SLO.alerts[0], short="1h")
    slow_reset = burn_alerts(replace(SLO, alerts=(one_window,)), outage.traffic())["1h"]
    assert slow_reset[over + 50]


def test_ratio_uses_a_left_open_window():
    # Six scrapes, one minute apart. rate(x[5m]) at minute 5 must not see the scrape at minute 0.
    traffic = Traffic([10] * 5, [10, 0, 0, 0, 0])
    assert traffic.ratio(5, 5) == 0
    assert traffic.ratio(6, 5) == 0.2


def test_no_traffic_is_not_an_alert():
    assert not any(plain_alert(Traffic([0] * 60, [0] * 60), 0.001))


def test_fewer_false_pages_over_a_synthetic_month():
    traffic, placed = month(seed=1)
    burn = burn_alerts(SLO, traffic)
    _, false_pages = score(burn["1h"], placed)
    _, false_plain = score(plain_alert(traffic, 0.01), placed)
    assert len(false_pages) <= 1 < len(false_plain)


def test_incidents_do_not_overlap():
    _, placed = month(seed=3)
    assert len(placed) == 4
    ends = [end for _, _, end in placed]
    assert all(start - end >= DAY for end, (_, start, _) in zip(ends, placed[1:], strict=False))
    assert ends[-1] <= 30 * DAY


def test_starts_counts_episodes():
    assert starts([True, True, False, True]) == [0, 3]
