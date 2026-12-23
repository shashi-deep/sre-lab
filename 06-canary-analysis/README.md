# 06 Canary analysis

A judge that decides from request data whether a canary release is worse than the current version. Comparing
averages is common but rejects many good releases. This judge uses statistical tests for latency, slow requests
and errors, and the demo counts how often it and the average check are wrong on simulated releases.

## Run it

```
uv run python 06-canary-analysis/demo.py           # about 45 seconds
uv run pytest 06-canary-analysis
python canary.py baseline.csv canary.csv           # other data: latency_ms,ok with ok 1 or 0
```

## Result

This is a simulation. Latency is log-normal with a median of 100 ms, and 0.5% of requests fail.

```
500 requests each side              average +10%   same, errors +1 pt           statistics
no change                                  39.3%                 2.7%                 0.8%  false alarms
everything 20% slower                      99.0%                98.3%                98.0%  caught
3% of requests 5x slower                   77.1%                62.5%                11.2%  caught
errors 0.5% -> 2%                          98.6%                71.8%                19.4%  caught
everything 5% slower                       47.8%                14.5%                 9.1%  caught

2000 requests each side             average +10%   same, errors +1 pt           statistics
no change                                  41.4%                 0.0%                 0.8%  false alarms
everything 20% slower                     100.0%               100.0%               100.0%  caught
3% of requests 5x slower                   84.8%                75.6%                75.2%  caught
errors 0.5% -> 2%                         100.0%                90.8%                95.4%  caught
everything 5% slower                       41.7%                 1.2%                42.2%  caught
```

- "Fail if latency or errors are 10% worse" rejects 4 in 10 harmless releases. Almost all of that is the error
  rate, because 10% more of a handful of errors is a single request.
- Allowing one extra percentage point of errors fixes most of that, and with 2000 requests it is a decent check.
  It cannot see a 5% slowdown, and it does not show when there are too few requests to decide.
- The statistical judge keeps false alarms under the 1% it is set to, at both sizes.
- With 500 requests the judge missed at least 4 in 5 of the error and tail problems. A pass means "no proof of
  harm", not "no harm", so use enough traffic.

Judging more often raises the number of false alarms:

```
=== 2. Judging after every 200 requests, up to 10 times
                                    false alarms   20% slower: caught       after (median)
one look at the end                         0.9%               100.0%        2000 requests
10 looks at 1% each                         2.9%               100.0%         200 requests
10 looks sharing the 1%                     0.2%               100.0%         400 requests
```

Ten looks at 1% each triple the false alarms. Splitting the 1% between the looks brings them down to 0.2% and
still stops the bad release after 400 requests instead of 2000.

## How it works

`canary.py` uses only the standard library and makes three one-sided checks:

1. Latency: a Mann-Whitney U test. It compares ranks, so one very slow request cannot decide it.
2. Slow requests: which side has more requests above the 95th percentile of both together. The first test
   hardly notices when only 3% of requests get much slower, and this one does.
3. Errors: Fisher's exact test, which stays correct when there are only a few errors.

Each check gets a third of the 1%, because three checks are three chances of a false alarm. The tests compare
both formulas with exact counting.

## Limits

- Requests are independent here. Real ones come in bursts, which makes p-values too small and raises false
  alarms.
- With very much traffic, the judge fails a canary for a difference too small to matter. Real systems add a
  minimum size of effect. This one does not.
- Compare with a baseline that runs at the same time as the canary, not with yesterday.

## Sources

- [Canarying releases](https://sre.google/workbook/canarying-releases/), SRE Workbook.
- [Spinnaker's canary judge](https://spinnaker.io/docs/guides/user/canary/judge/) also uses the Mann-Whitney U
  test, with a tolerance for small effects.
- [How not to run an A/B test](https://www.evanmiller.org/how-not-to-run-an-ab-test.html): the problem with
  looking early.
