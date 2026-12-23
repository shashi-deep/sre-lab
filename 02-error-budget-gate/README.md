# 02 Error budget gate

"Is the error rate fine right now?" lets a deploy through on a calm afternoon, even when last week
used up the whole error budget. This gate looks at the full SLO window and answers ship, slow or
freeze. People can overrule it, but never quietly.

## Run it

```
uv run python 02-error-budget-gate/demo.py         # under a second
uv run pytest 02-error-budget-gate
```

In a pipeline, the exit code decides: 0 ship, 3 slow, 4 freeze.

```
python gate.py check slo.json --commit a1b2c3 --kind feature
python gate.py override checkout --commit a1b2c3 --by dev-1 --approved-by lead-2 \
    --reason "tax rates change at midnight" --hours 2
python gate.py audit --head SAVED_HASH
```

`slodata.py` shows the JSON it expects: requests and errors per day, plus the last hour.

## Result

Synthetic data, SLO 99.9% over 28 days. "healthy-now" is the usual check on the last hour.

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

The healthy-now check shipped in four of these five cases. An override names one commit, two people
and an end time:

```
a1b2c3 at 10:00: FREEZE: 104% of the budget is spent; expected end of freeze: 2027-01-02
dev-1 approves their own override: refused, somebody else has to approve the override
a1b2c3 at 10:05: SHIP: override by dev-1, approved by lead-2: tax rates change at midnight (was freeze: ...)
d4e5f6 at 10:06: FREEZE: 104% of the budget is spent; expected end of freeze: 2027-01-02
```

## How it works

1. The rules are in [policy.toml](policy.toml), so they are agreed before the argument starts.
2. **No data is not good news.** Old data and missing days freeze the gate.
3. **Fixes always ship.** Rollbacks, reliability work and security fixes pass even when the budget is
   gone or the metrics are down. That is when you need them most.
4. **A freeze has an end date.** The gate rolls the window forward, assuming ordinary days, until
   the bad days drop out. A test checks that date against the day the gate really opens.
5. **The log is a hash chain.** Every decision and override holds the hash of the entry before it.
   Editing, removing or reordering entries breaks the chain, and then only fixes ship.

## Limits

- Cutting entries off the end leaves a valid chain. `audit --head` finds it, but only if you saved
  the last hash somewhere else, such as in the deploy record. Whoever can rewrite the whole file and
  that hash can still cheat.
- Names are taken on trust. Real use needs them to come from your login system.
- `--kind` is taken on trust too. It is logged, so a wrong "security fix" can be found later.
- Two writers at the same moment can break the chain. Run one gate at a time per log.
- A service younger than the SLO window counts as missing data.

## Sources

- [Example error budget policy](https://sre.google/workbook/error-budget-policy/), SRE Workbook: a
  freeze for everything except P0 issues and security fixes. The slow step, the override and the
  numbers in the policy file are mine.
