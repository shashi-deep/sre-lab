# 06 Canary analysis

A canary release gets a small share of traffic, and somebody has to decide whether it is worse.
Comparing averages is easy and often wrong. This judge uses three statistical tests, and the demo counts
how often it and the simple check are wrong on thousands of simulated releases with a known truth.

## Run it

```
uv run python 06-canary-analysis/demo.py           # about 45 seconds
uv run pytest 06-canary-analysis
python canary.py baseline.csv canary.csv           # your own data: latency_ms,ok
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

- "Fail if latency or errors are 10% worse" rejects 4 in 10 harmless releases. Almost all of that is
  the error rate: 10% more of a handful of errors is one unlucky request.
- Allowing one extra percentage point of errors fixes most of that. With 2000 requests it is a decent
  check. It cannot see a 5% slowdown, and nothing tells you when you have too few requests for it.
- The statistical judge keeps false alarms under the 1% it was asked for, at both sizes.
- **It is not magic.** With 500 requests it missed 4 in 5 of the error and tail problems. A pass means
  "no proof of harm", not "no harm". Use enough traffic.

Looking more often also has a price:

```
=== 2. Judging after every 200 requests, up to 10 times
                                    false alarms   20% slower: caught       after (median)
one look at the end                         0.9%               100.0%        2000 requests
10 looks at 1% each                         2.9%               100.0%         200 requests
10 looks sharing the 1%                     0.2%               100.0%         400 requests
```

Ten looks at 1% each triple the false alarms. Splitting the 1% between the looks removes them and
still stops the bad release after 400 requests instead of 2000.

## How it works

`canary.py` uses only the standard library and makes three one-sided checks:

1. **Latency:** Mann-Whitney U test. It compares ranks, so one very slow request cannot decide it.
2. **Slow requests:** which side has more requests above the 95th percentile of both together? The
   first test hardly notices when only 3% of requests get much slower. This one is for that.
3. **Errors:** Fisher's exact test, which stays correct when there are only a few errors.

Each check gets a third of the 1%, because three checks are three chances to fail by luck. The tests
compare both formulas with exact counting on small samples.

## Limits

- Requests are independent here. Real ones come in bursts, which makes p-values too small and
  raises false alarms.
- With very much traffic, the test will fail a canary for a difference nobody cares about. Real
  systems add a minimum size of effect. This one does not.
- Compare with a baseline that runs at the same time as the canary, not with yesterday.

## Sources

- [Canarying releases](https://sre.google/workbook/canarying-releases/), SRE Workbook.
- [Spinnaker's canary judge](https://spinnaker.io/docs/guides/user/canary/judge/) also uses the
  Mann-Whitney U test, with a tolerance for small effects.
- [How not to run an A/B test](https://www.evanmiller.org/how-not-to-run-an-ab-test.html): the
  problem with looking early.
