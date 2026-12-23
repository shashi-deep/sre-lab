# 05 Load shedding

A server that accepts everything does not slow down gently at twice its capacity. The queue grows
until every answer arrives after its user has left, and useful work drops to zero. This shows the
collapse, then keeps the server useful with an adaptive concurrency limit and request priorities.

## Run it

```
uv run python 05-load-shedding/demo.py             # about 50 seconds
uv run pytest 05-load-shedding
```

## Result

Measured over real local TCP connections. The work itself is simulated: 10 workers, 50 ms per
request, so 200 requests a second at best. Users wait at most 500 ms.

```
=== 1. Useful answers per second (p99 latency), after 4 s at each load
                                    100/s             200/s             400/s             600/s
no limit                       96 (78 ms)      209 (313 ms)       0 (4346 ms)          0 (none)
fixed limit of 40              96 (78 ms)      205 (204 ms)      201 (206 ms)      200 (208 ms)
adaptive limit                 94 (70 ms)      201 (157 ms)      202 (254 ms)      200 (267 ms)
adaptive + priorities          95 (79 ms)      198 (126 ms)      204 (220 ms)      205 (236 ms)

=== 2. Critical requests answered in time (they are 25% of the traffic)
no limit                             100%              100%                0%                0%
fixed limit of 40                    100%               98%               48%               32%
adaptive limit                       100%               97%               48%               31%
adaptive + priorities                100%              100%              100%              100%

=== 3. 150/s, and the work gets 4 times slower for 5 s
       (capacity drops to 50/s, then returns)
                          useful while slow   useful after   limit before, during
no limit                                0/s            0/s             none, none
fixed limit of 40                       6/s          157/s                 40, 40
adaptive limit                         40/s          157/s                  16, 9
adaptive + priorities                  46/s          152/s                 24, 16
```

- At twice its capacity, the server without a limit gives 0 useful answers a second. With any limit it
  stays at about 200.
- **A well-chosen fixed limit is just as good, until something changes.** When the work became four
  times slower, 40 was far too high and 6 of 50 possible answers a second were useful. The adaptive
  limit came down by itself and kept 40.
- Without priorities, a limit rejects important and unimportant work alike.
- After the slow phase, the server without a limit was still at 0. It was working through old requests.

Users arrive at random moments, so a row can be slightly above or below the round number.

## How it works

`shedding.py` has four small classes. `AdaptiveLimit` looks at the requests that finished in the last
100 ms. If any took longer than 250 ms, half of what users accept, it cuts the limit by 20%. If all
were fast and the limit had turned something away, it adds one. `PriorityLimit` lets batch work use
only half of the limit. A rejected request gets its answer at once and costs almost nothing.

`loadtest.py` sends requests at a fixed rate, no matter how slow the answers are. A test that waits
for each answer before sending the next would slow down with the server and hide the collapse.

## Limits

- The work is a timed wait. Real servers also get slower per request when they are crowded, which
  makes the collapse worse.
- You still choose a number: the latency target. It is easier to choose than a limit, because it comes
  from what users accept.
- If critical requests alone exceed the capacity, they get rejected too.
- Clients that retry every rejection bring the load back. See [04](../04-retry-storm).

## Sources

- [Using load shedding to avoid overload](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/),
  Amazon Builders' Library: useful throughput against total throughput, and testing past the limit.
- [Netflix concurrency-limits](https://github.com/Netflix/concurrency-limits): the library version of
  this idea, with better algorithms that compare latencies instead of using a fixed target.
- [Handling overload](https://sre.google/sre-book/handling-overload/): criticality levels.
