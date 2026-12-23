# sre-lab

Reproductions of common reliability problems: noisy alerts, unsafe deploys, retry storms, overload,
unreliable incident records and backups that cannot be restored. Each project recreates one problem on a single machine, applies a fix and
measures both.

| Project | Problem | Approach and result |
| --- | --- | --- |
| [01 SLO burn-rate alerts](01-slo-burn-rate-alerts) | Threshold alerts fire on harmless blips and miss slow burns | Prometheus rules generated from an SLO file and tested with promtool. False pages fall from 14.2 a month to 0.1, but a 5% error rate takes longer to detect |
| [02 Error budget gate](02-error-budget-gate) | Changes ship on a calm day although the error budget is spent | A deploy gate that answers ship, slow or freeze from the whole SLO window. Overrides need a second person and are kept in a hash-chained log |
| [03 Chaos proxy](03-chaos-proxy) | HTTP clients are only tested against servers that work | A TCP proxy that delays, cuts and resets responses, and a comparison of standard-library clients behind it. Some hang despite a timeout, and some return truncated data without an error |
| [04 Retry storm](04-retry-storm) | Retries keep a service down after the original fault is gone | Three service layers and a database over local connections. One request becomes 64 attempts. Retry budgets and circuit breakers let the system recover |
| [05 Load shedding](05-load-shedding) | An overloaded server works on requests whose callers have left | An adaptive concurrency limit with priorities. At twice its capacity the server gives about 200 useful answers a second, against none without a limit |
| [06 Canary analysis](06-canary-analysis) | Comparing averages rejects good releases | Statistical tests for latency, tail and errors, measured on simulated releases. False alarms fall from 39% to 0.8%, but small problems need more traffic to show |
| [07 Incident timeline](07-incident-timeline) | Clocks that disagree put events in the wrong order | Clock correction, duplicate removal and a blameless postmortem draft. The right deploy is suggested in 99% of synthetic incidents, against 43% with raw timestamps |
| [08 Backup restore drill](08-backup-restore-drill) | A backup job reports success and the backup is useless | A drill that restores to a scratch server and checks age, readability, balance and login. Six backup jobs report success and six servers start, but only one of the backups passes |

## Run it

You need [uv](https://docs.astral.sh/uv/), and for project 08 also the PostgreSQL server programs. From this folder:

```
uv run python 04-retry-storm/demo.py     # every project has a demo.py that takes under a minute
uv run pytest 04-retry-storm             # tests for one project
uv run pytest                            # all tests, about a minute
```

The code needs Python 3.11 or newer and uses only the standard library. pytest and ruff are the only
development tools.

## Layout

Each numbered folder is self-contained: a README with results and sources, `demo.py`, the source files, and
the tests next to them in `test_*.py`.

[CI](.github/workflows/ci.yml) runs the tests and the demo of every project on Linux. For project 01 it
also downloads promtool, pinned by version and checksum, and runs the generated alert rules in it. Sample
output in the READMEs comes from Windows unless it says otherwise.

## Scope and limits

- All services, traffic and incidents are synthetic. Where a result comes from a simulation and not from a
  measurement, the README of that project says so.
- The scenarios were designed together with the fixes. The results cover these known cases and do not predict
  results on other systems.
- Projects 03, 04, 05 and 08 measure real time on one machine, so their numbers vary slightly between
  runs.
- The projects explain and measure techniques. Where an established tool exists, the README names it, and
  that tool is the better choice for production.
- The tests were checked by removing the fix from a copy of each project. At least one test failed every
  time.

## Licence

[MIT](LICENSE)
