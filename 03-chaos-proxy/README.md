# 03 Chaos proxy

A TCP proxy that delays, cuts, resets or trickles a server's response, to test how HTTP clients behave when
the network fails. The demo sends the same GET through it with several standard-library clients and shows
which ones hang and which return incomplete data without an error.

## Run it

```
uv run python 03-chaos-proxy/demo.py               # about 7 seconds
uv run pytest 03-chaos-proxy
python chaosproxy.py --listen 9000 --to 127.0.0.1:8000 --fault dribble    # for another client
```

## Result

Measured on local connections with Python 3.11. The server is healthy, and the proxy causes every fault.

| Client | latency 300 ms | no reply | reset once | reset midway, once | cut short | closed late | small pieces | 20 bytes per 200 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| one `recv()` | ok | **hangs** | error | **wrong data** | **wrong data** | ok | **wrong data** | **wrong data** |
| read until close | ok | **hangs** | error | error | **wrong data** | **hangs** | ok | **hangs** |
| `urlopen`, no timeout | ok | **hangs** | error | error | error | ok | ok | **hangs** |
| `urlopen(timeout=1)` | ok | error | error | error | error | ok | ok | **hangs** |
| the same, `copyfileobj` to a file | ok | error | error | error | **wrong data** | ok | ok | **hangs** |
| one deadline for everything | ok | error | error | error | error | ok | ok | error |
| deadline and up to 3 tries | ok | error | ok | ok | error | ok | ok | error |

"Hangs" means still waiting after 4 seconds. "Error" is a good outcome here, because the client failed fast
and reported it. All clients return the right data when there is no fault.

- `timeout=1` does not limit the request to one second. It limits each wait for data, and a server that sends
  20 bytes every 200 ms never reaches it. This response would take about 40 seconds. Only a deadline over the
  whole request stops it.
- A download with `shutil.copyfileobj` can lose data without an error. The connection closed after 1000 bytes,
  and the client saved 885 of 3800 body bytes although `Content-Length` was there. `read()` without a size does
  raise `IncompleteRead`. A
  [comment in CPython](https://github.com/python/cpython/blob/v3.14.0/Lib/http/client.py#L480-L483)
  says raising would be ideal, but might break compatibility. Compare the size after the download.

## How it works

- `chaosproxy.py` uses asyncio. A fault is a record with a delay, a chunk size, a gap, where to cut, and how
  many connections to break.
- A real reset needs `SO_LINGER` set to zero before closing. On Windows it also needs the selector event loop.
  The default loop shuts the socket down first, so the client sees a normal close. A test checks that the client
  gets `ConnectionResetError`.
- `total_deadline` uses a socket that sets its timeout to the remaining time before every read. The alternative,
  a timer that shuts the socket down from another thread, is less reliable. On Windows it does not wake a read
  that is already waiting. On Linux the shutdown looks like the normal end of a response without a
  `Content-Length`.
- Retries are safe here because GET changes nothing. The tries share one deadline.

## Limits

- Only the server-to-client direction is changed. There is no TLS, HTTP/2 or packet loss.
- The table describes these functions, not every Python HTTP library.
- Local connections add almost no delay of their own, so timing problems are simpler than on a real network.

## Sources

- [Toxiproxy](https://github.com/Shopify/toxiproxy) (Shopify) is the established tool, with similar faults and
  an API. Use it for real test suites. This proxy shows how each fault works.
- [Timeouts, retries and backoff with jitter](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/),
  Amazon Builders' Library.
