# 02 Error budget gate

A deploy gate that reads the full SLO window and answers ship, slow or freeze. A check of the current error
rate lets a deploy through on a calm afternoon even when last week used up the whole error budget. Overrides
are possible, but they need a second person and are logged.

## Run it

```
uv run python 02-error-budget-gate/demo.py         # under a second
uv run pytest 02-error-budget-gate
```

In a pipeline the exit code decides: 0 for ship, 3 for slow, 4 for freeze.

```
python gate.py check slo.json --commit a1b2c3 --kind feature
python gate.py override checkout --commit a1b2c3 --by dev-1 --approved-by lead-2 \
    --reason "tax rates change at midnight" --hours 2
python gate.py audit --head SAVED_HASH
```

`slodata.py` shows the JSON it expects: requests and errors per day, plus the last hour.

## Result

The data is synthetic, with an SLO of 99.9% over 28 days. "healthy-now" looks only at the last hour. Part of
the demo output:

```
bad day 9 days ago, calm now    healthy-now: ship    budget: slow
                                20% of the budget is left: canary first, one deploy a day
two bad days, calm now          healthy-now: ship    budget: freeze
                                104% of the budget is spent; expected end of freeze: 2027-01-02
incident right now              healthy-now: freeze  budget: freeze
                                the last hour is burning budget 30 times too fast
metrics stopped 9 hours ago     healthy-now: ship    budget: freeze
                                the SLO data is from 2026-12-14T01:00:00+00:00, so it proves nothing
three days of metrics missing   healthy-now: ship    budget: freeze
                                3 of 28 days have no data, such as 2026-12-09
```

The healthy-now check ships in four of these five cases. An override names one commit, two people and an
end time:

```
a1b2c3 at 10:00: FREEZE: 104% of the budget is spent; expected end of freeze: 2027-01-02
dev-1 approves their own override: refused, somebody else has to approve the override
a1b2c3 at 10:05: SHIP: override by dev-1, approved by lead-2: tax rates change at midnight (was freeze: ...)
d4e5f6 at 10:06: FREEZE: 104% of the budget is spent; expected end of freeze: 2027-01-02
```

## How it works

- The thresholds are in [policy.toml](policy.toml), so they can be agreed and reviewed in advance.
- Old data and missing days freeze the gate, because neither shows that the service is healthy.
- Rollbacks, reliability work and security fixes always ship, including when the budget is low or spent and
  when the metrics are old or incomplete.
- A freeze has an expected end date. The gate rolls the window forward, assuming ordinary days, until the
  bad days drop out. A test compares that date with the day on which the gate opens.
- The log is a hash chain. Every decision and override holds the hash of the entry before it, so editing,
  removing or reordering entries breaks the chain. After that, only fixes ship.

## Limits

- Cutting entries off the end leaves a valid chain. `audit` prints the last hash, and `audit --head` finds the
  cut if that hash was saved somewhere else, such as in the deploy record. Someone who can rewrite both the
  file and the saved hash can still hide a change.
- Names are not verified. Real use needs them to come from a login system.
- `--kind` is not verified either. It is logged, so a wrong "security fix" can be found later.
- Two writers at the same moment can break the chain. Run one gate at a time per log.
- A service younger than the SLO window counts as missing data.

## Sources

- [Example error budget policy](https://sre.google/workbook/error-budget-policy/), SRE Workbook: a freeze for
  everything except P0 issues and security fixes. The slow step, the override and the numbers in the policy
  file do not come from the workbook.
