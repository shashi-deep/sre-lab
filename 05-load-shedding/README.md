# 05 Load shedding

A server that rejects work it cannot finish in time, using an adaptive concurrency limit and request
priorities. Without a limit, a server at twice its capacity builds a queue until every answer arrives after its
user has left, and useful work drops to zero. The demo measures that collapse and compares it with fixed and
adaptive limits.

## Run it

```
uv run python 05-load-shedding/demo.py             # about 50 seconds
uv run pytest 05-load-shedding
```

## Result

Measured over real local TCP connections. The work itself is simulated: 10 workers and 50 ms per request, so
200 requests a second at best. Users wait at most 500 ms.

```
=== 1. Useful answers per second (p99 latency), after 4 s at each load
                                    100/s             200/s             400/s             600/s
no limit                       96 (78 ms)      210 (312 ms)       0 (4331 ms)          0 (none)
fixed limit of 40              95 (78 ms)      204 (204 ms)      200 (207 ms)      200 (205 ms)
adaptive limit                 96 (65 ms)      201 (157 ms)      201 (254 ms)      194 (264 ms)
adaptive + priorities          95 (65 ms)      196 (126 ms)      205 (219 ms)      204 (235 ms)

=== 2. Critical requests answered in time (they are 25% of the traffic)
no limit                             100%              100%                0%                0%
fixed limit of 40                    100%               97%               46%               34%
adaptive limit                       100%               95%               45%               33%
adaptive + priorities                100%              100%              100%              100%

=== 3. 150/s, and the work gets 4 times slower for 5 s
       (capacity drops to 50/s, then returns)
                          useful while slow   useful after   limit before, during
no limit                                0/s            0/s             none, none
fixed limit of 40                       6/s          157/s                 40, 40
adaptive limit                         45/s          155/s                 15, 10
adaptive + priorities                  45/s          153/s                 24, 17
```

- At twice its capacity, the server without a limit gives 0 useful answers a second. With any limit it stays at
  about 200.
- A well-chosen fixed limit is as good as the adaptive one until conditions change. When the work became four
  times slower, 40 was far too high, and 6 of 50 possible answers a second were useful. The adaptive limit came
  down by itself and kept 45.
- Without priorities, a limit rejects important and unimportant work alike.
- After the slow phase, the server without a limit was still at 0, because it was working through old requests.

Users arrive at random moments, so a row can be slightly above or below the round number.

## How it works

- `AdaptiveLimit` in `shedding.py` looks at the requests that finished in the last 100 ms. If any took longer
  than 250 ms, half of what users accept, it cuts the limit by 20%. If all were fast and the limit had turned
  something away, it adds one.
- `PriorityLimit` lets batch work use only half of the limit.
- A rejected request gets its answer at once and costs almost nothing.
- `loadtest.py` sends requests at a fixed rate, however slow the answers are. A test that waits for each answer
  before sending the next would slow down with the server and hide the collapse.

## Limits

- The work is a timed wait. Real servers also get slower per request when they are crowded, which makes the
  collapse worse.
- One number still has to be chosen: the latency target. It is easier to choose than a limit, because it comes
  from what users accept.
- If critical requests alone exceed the capacity, they get rejected too.
- Clients that retry every rejection bring the load back. See [04](../04-retry-storm).

## Sources

- [Using load shedding to avoid overload](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/),
  Amazon Builders' Library: useful throughput against total throughput, and testing past the limit.
- [Netflix concurrency-limits](https://github.com/Netflix/concurrency-limits): the library version of this idea,
  with better algorithms that compare latencies instead of using a fixed target.
- [Handling overload](https://sre.google/sre-book/handling-overload/): criticality levels.
