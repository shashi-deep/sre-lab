# 04 Retry storm

A reproduction of an outage that retries keep alive. A database freezes for two seconds and is healthy again,
but the service stays down, because every layer is still retrying and the retries alone exceed what the
database can serve. The demo builds this with real local connections and measures which retry settings let the
system recover.

## Run it

```
uv run python 04-retry-storm/demo.py               # about 45 seconds
uv run pytest 04-retry-storm
```

## Result

Requests go user, web, app, data, database. The Google SRE book says that 4 attempts in each of 3 layers give
64 attempts on the database. All counts below come from the database's own log.

```
=== 1. One user request while the database is down: attempts that reach it
no retries                   1
4 tries in every layer      64
+ backoff                   64
+ backoff and jitter        64
retry in one layer only      4
+ 10% retry budget          25
+ circuit breaker            5

=== 2. 40 users a second. The database freezes for 2 s,
       then is healthy again. The run continues for 8 more seconds.
                           attempts  per user   busiest     users  recovered
                                                 second    failed  after
no retries                      480       1.0        41       20%  0.5 s
4 tries in every layer        12990      27.1      2269       83%  NOT IN TIME
+ backoff                      8471      17.6      1394       83%  NOT IN TIME
+ backoff and jitter          10362      21.6      1724       83%  NOT IN TIME
retry in one layer only        1680       3.5       171       83%  NOT IN TIME
+ 10% retry budget              547       1.1        82       24%  1.0 s
+ circuit breaker               402       0.8        44       20%  0.4 s

=== 3. 100 callers fail at the same instant: most retries within 50 ms
backoff                    100 of 300
backoff and jitter          59 of 300
```

- The count of 64 is confirmed. Backoff and jitter do not change it, because they move attempts in time and do
  not reduce them.
- The database serves 160 requests a second and users send 40. Retries raise that to over 2000, so after the
  freeze it only works on requests whose callers have already gone.
- Retrying in one layer was not enough here. 4 tries times 40 users is 160 a second, exactly what the database
  can serve, so nothing is left to clear the queue. More spare capacity would change this result.
- A retry budget or a circuit breaker recovers in about a second, because both limit retries as a share of
  traffic.
- The budget still allows 25 attempts for a single request, because each layer has 10 saved-up retries. Over
  500 requests it stays under 1.5 per request, which a test checks.
- No setting served clearly more users than "no retries". The outage was total, and retries help with rare,
  random failures.

## How it works

`services.py` has the layers, the database and the client with its policy (attempts, backoff, jitter, budget,
breaker). The database serves one request at a time, in order, and cannot tell that a caller has given up. Each
layer waits long enough for four attempts of the layer below. Users arrive at a fixed rate and give up after
one second.

## Limits

- All services run in one process per experiment. The connections are real, but the database work is a timed
  wait and not a query.
- The results cover one capacity, one kind of outage and one run per setting. The output above is from Windows.
  On Linux in CI the same settings recovered and the same ones did not, attempts were up to 7% lower, and the
  jitter peak was 43 instead of 59.
- "Not in time" means within 8 seconds. The full recovery time was not measured.
- The web and app layers do not stop working for users who left. Passing the deadline down would help every
  row, and is not built here.

## Sources

- [Addressing cascading failures](https://sre.google/sre-book/addressing-cascading-failures/): the 64, and the
  advice to retry in one layer and use a retry budget.
- [Handling overload](https://sre.google/sre-book/handling-overload/): the 10% budget per client.
- [Metastable failures in distributed systems](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)
  (HotOS 2021): why such an outage continues after its trigger is gone.
