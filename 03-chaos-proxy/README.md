# 03 Chaos proxy

Most HTTP clients are only tested against a server that works. This TCP proxy sits in between and
delays, cuts, resets or trickles the response. Then it runs seven ways of writing the same GET
through nine network conditions, to see which ones hang and which return wrong data without an error.

## Run it

```
uv run python 03-chaos-proxy/demo.py               # about 7 seconds, 63 combinations
uv run pytest 03-chaos-proxy
python chaosproxy.py --listen 9000 --to 127.0.0.1:8000 --fault dribble    # your own client
```

## Result

Measured on real local connections, Python 3.11. The server is healthy; the proxy causes every fault.

| Client | latency 300 ms | no reply | reset once | reset midway, once | cut short | closed late | small pieces | 20 bytes per 200 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| one `recv()` | ok | **hangs** | error | **wrong data** | **wrong data** | ok | **wrong data** | **wrong data** |
| read until close | ok | **hangs** | error | error | **wrong data** | **hangs** | ok | **hangs** |
| `urlopen`, no timeout | ok | **hangs** | error | error | error | ok | ok | **hangs** |
| `urlopen(timeout=1)` | ok | error | error | error | error | ok | ok | **hangs** |
| the same, `copyfileobj` to a file | ok | error | error | error | **wrong data** | ok | ok | **hangs** |
| one deadline for everything | ok | error | error | error | error | ok | ok | error |
| deadline and up to 3 tries | ok | error | **ok** | **ok** | error | ok | ok | error |

"Hangs" means still waiting after 4 seconds. "Error" is a good outcome here: the client failed fast
and said so. All seven clients are fine without a fault.

Two results are worth knowing:

- **`timeout=1` did not limit the request to one second.** It limits each wait for data. A server that
  sends 20 bytes every 200 ms never trips it, and this response would take about 40 seconds. Only a
  deadline over the whole request stops it.
- **Downloading with `shutil.copyfileobj` can lose data silently.** The connection closed after 1000
  bytes and the client saved 885 of 3800 body bytes with no exception, although `Content-Length` was
  there. `read()` without a size does raise `IncompleteRead`. A
  [comment in CPython](https://github.com/python/cpython/blob/v3.14.0/Lib/http/client.py#L480-L483)
  says raising would be ideal, but might break compatibility. Compare the size yourself.

## How it works

- `chaosproxy.py` is about 200 lines of asyncio. A fault is a small record: delay, chunk size, gap,
  where to cut, and how many connections to break.
- A real reset needs `SO_LINGER` set to zero before closing. On Windows it also needs the selector
  event loop. The default one shuts the socket down first, so the client sees a normal close. A
  test checks that the client really gets `ConnectionResetError`.
- `total_deadline` uses a timer that shuts the socket down. It must keep its own reference to the
  socket, because `http.client` drops its reference while the body is still arriving. My first version
  missed that and hung in the last column. The test for that cell stays.
- Retries are safe here because GET changes nothing. The three tries share one deadline.

## Limits

- Only the server-to-client direction is changed. No TLS, no HTTP/2, no packet loss.
- The table is about these seven functions, not about every Python HTTP library.
- Local connections have almost no delay of their own, so timing problems are simpler than in real life.

## Sources

- [Toxiproxy](https://github.com/Shopify/toxiproxy) (Shopify) is the established tool for this, with
  similar faults and an API. Use it for real test suites. I wrote this one to see how each fault works.
- [Timeouts, retries and backoff with jitter](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/),
  Amazon Builders' Library.
