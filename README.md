# sre-lab

Seven small projects on reliability engineering. Each one takes a problem that causes or prolongs
outages, reproduces it on one machine, and measures the fix.

Everything here is synthetic: invented services, invented traffic, public sources. Where a result
comes from a simulation, the project says so. No cloud account, no containers, no API keys.

| Project | Problem | What it shows | Measured result |
| --- | --- | --- | --- |
| [01 SLO burn-rate alerts](01-slo-burn-rate-alerts) | Threshold alerts are noisy and miss slow burns | Prometheus rules from an SLO file, checked with promtool | 0.1 false pages a month instead of 14.2, but 17 minutes instead of 6 to catch a 5% error rate |
| [02 Error budget gate](02-error-budget-gate) | Deploys ship on a calm day although the budget is gone | Ship, slow or freeze, with an override two people sign | Froze or slowed 4 cases that a "healthy now" check let through |
| [03 Chaos proxy](03-chaos-proxy) | Clients are only tested against servers that work | Seven HTTP clients through nine network conditions | `urlopen(timeout=1)` hangs on a slow trickle, and `copyfileobj` loses data without an error |
| [04 Retry storm](04-retry-storm) | Retries keep a service down after the cause is gone | Three service layers and a database over real connections | One request became 64. A 10% retry budget recovered in 1.0 s, plain retries not within 8 s |
| [05 Load shedding](05-load-shedding) | An overloaded server does work nobody waits for | Adaptive concurrency limit and priorities | At 2x load: 0 useful answers a second without a limit, about 200 with one |
| [06 Canary analysis](06-canary-analysis) | Comparing averages fails good releases | Three statistical tests, and the cost of looking early | 0.8% false alarms instead of 39%, but it needs about 2000 requests to catch small problems |
| [07 Incident timeline](07-incident-timeline) | Wrong clocks put events in the wrong order | Clock repair, duplicate removal, a blameless draft | Suggested the right deploy in 99% of invented incidents, against 43% with raw timestamps |

Each README also says where its approach is weak, and which established tool to use instead when there
is one.

## Run it

You need [uv](https://docs.astral.sh/uv/) and nothing else. From this folder:

```
uv run python 04-retry-storm/demo.py     # every project has a demo.py, all under a minute
uv run pytest 04-retry-storm             # tests for one project
uv run pytest                            # all tests, about a minute
```

Python 3.11 or newer, standard library only. pytest and ruff are the only development tools. Projects
03, 04 and 05 measure real time on local connections, so their numbers move a little between runs.

## Checks

[CI](.github/workflows/ci.yml) runs the tests and the demo of every project on Linux. For project 01
it also downloads promtool, pinned by version and checksum, and runs the generated alert rules in it.
I wrote this on Windows, so both systems are covered.

For every project I removed the fix from a copy and made sure that a test failed.
