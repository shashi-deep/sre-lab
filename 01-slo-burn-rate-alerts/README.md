# 01 SLO burn-rate alerts

This generates multi-window, multi-burn-rate Prometheus alerts from an SLO file and measures them against
plain threshold alerts. An alert such as "error rate over 1%" fires on harmless blips and stays silent while
a slow problem spends the whole error budget. The method is the one in the Google SRE Workbook.

## Run it

```
uv run python 01-slo-burn-rate-alerts/demo.py      # about 10 seconds
uv run pytest 01-slo-burn-rate-alerts
cd 01-slo-burn-rate-alerts
uv run python burnrate.py slo.toml                 # print the Prometheus rules
```

[slo.toml](slo.toml) is the input and [rules/checkout.rules.yml](rules/checkout.rules.yml) is the output.

## Result

All traffic is synthetic. The SLO is 99.9% over 30 days.

```
=== 1. Time until each alert fires (steady traffic, one problem at a time)
                                      budget used  > 0.1% for 5m    > 1% for 5m     burn: page   burn: ticket
everything fails                            69.4%          6 min          6 min          1 min          4 min
5% of requests fail                         13.9%          6 min          6 min         17 min     1 h 18 min
0.8% fail                                   13.3%          6 min          never     4 h 29 min     8 h 13 min
0.3% fail, for two days                     20.0%          7 min          never          never    22 h 21 min
3% fail for 3 minutes, then fine             0.2%          6 min          never          never          never

=== 2. 20 synthetic months, each with 90 harmless blips and 4 incidents
                                    > 0.1% for 5m    > 1% for 5m     burn: page   burn: ticket
false alarms per month                       38.1           14.2            0.1            9.2
full outage, 20 min                         6 min          6 min          1 min          2 min
5% errors, 90 min                           6 min          6 min         17 min          14/20
0.8% errors, 12 h                           6 min          13/20     4 h 20 min          19/20
0.25% errors, 5 days                        8 min          never          never    20 h 46 min
(median time to detect; n/20 means it was only caught in that many months)
173 of 184 false tickets came within 3 days after an incident

=== 3. Where burn-rate alerts are weak: about 5 requests a minute, no incidents
                                    > 0.1% for 5m    > 1% for 5m     burn: page   burn: ticket
false alarms per month                        2.8            2.8            3.2            0.8
```

- False pages fall from 14.2 a month to 0.1, and no incident is missed by both the page and the ticket alert.
- Detection is slower for moderate problems. A 5% error rate pages after 17 minutes instead of 6.
- The ticket alert is noisy after an incident, because its 3-day window still contains it. Group those
  repeats into the open ticket.
- On a quiet service the page alert is no better than the plain one. At night, one failed request is enough
  to fire it.

## How it works

1. `burnrate.py` computes each burn rate from the share of the budget that may be spent in a window. For
   example, 2% in 1 hour of a 30-day SLO gives 14.4. It refuses an alert that would need more than 100%
   errors to fire.
2. Each alert has a long window, which shows that the problem is serious, and a short one, which shows that
   it is still happening.
3. `traffic.py` generates the traffic and evaluates the rules once a minute, using the same left-open
   windows as [Prometheus](https://prometheus.io/docs/prometheus/latest/querying/basics/).
4. CI checks that evaluator against Prometheus itself. `traffic.py` writes
   [promtool tests](rules/checkout.test.yml) that name the exact minute each alert starts and stops, and the
   minute before. CI downloads promtool 3.17.0, checks its SHA-256 and runs them. It then removes the short
   window from one rule and requires the tests to fail. From the CI log:

```
Checking rules/checkout.rules.yml
  SUCCESS: 8 rules found
Processing test file: rules/checkout.test.yml
  SUCCESS
```

The plain alerts are in their own rule group, and promtool evaluates groups in random order unless
`group_eval_order` is set. Without it, an alert can read a ratio that is one minute old. Keep an alert in the
same group as the recording rules it reads, as the generated file does.

## Limits

- The blips and incidents were chosen for this comparison. Other traffic gives a different ratio of false
  alarms.
- A "false alarm" is an alert that starts outside an incident and the six hours after it.
- promtool checks the steady scenarios, not the 20 random months.
- The rules are request-based and cover one SLO per file. Latency SLOs are not supported.

## Sources

- [Alerting on SLOs](https://sre.google/workbook/alerting-on-slos/), SRE Workbook: the method, the
  recommended windows and the warning about low traffic.
- [promtool rule tests](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/).
- [Sloth](https://github.com/slok/sloth) and [Pyrra](https://github.com/pyrra-dev/pyrra) generate such rules
  for production use and are the better choice there.
