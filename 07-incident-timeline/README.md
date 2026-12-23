# 07 Incident timeline

After an incident, somebody merges alerts, deploys and chat into one timeline by timestamp. If the
clocks disagree by a few minutes, the order is wrong, and so are the numbers and the suspected cause.
This repairs the clocks and the duplicates, computes the times and writes a blameless draft.

## Run it

```
uv run python 07-incident-timeline/demo.py         # a few seconds
uv run pytest 07-incident-timeline
cd 07-incident-timeline && uv run python timeline.py example
```

[example](example) holds one incident as JSON, and the [draft](example/postmortem-draft.md) made from it.

## Result

All incidents are invented, so the truth is known. In the example, the raw records say the team
reacted before the problem began, and point at the wrong deploy:

```
  time to detect: -1 min 04 s
  trigger: deploy of emails v17 finished
  truth: 2 min 40 s, checkout v142
```

After repair, the same records give:

```
| Time to detect | 2 min 29 s | the first alert or report |
| Time to mitigate | 20 min 30 s | errors under the limit |
| Time to resolve | 1 h 37 min 15 s | someone wrote `!resolved` |

deploy of checkout v142 finished, 3 min 19 s before errors rose. Close in time is a lead,
not a proof.

- monitoring: -213 s, from 2 events also seen in chat
- deploys: +283 s, from 4 events also seen in chat
```

Over 300 invented incidents, with clocks wrong by up to 4 minutes (monitoring) and 6 (deploys):

```
                                   raw  repaired
time to detect, error (s)           24        17
time to mitigate, error (s)          9         9
time to resolve, error (s)         120        18
worst error in detect (s)          253       110
right deploy suggested             43%       99%
detected before it began            6%        0%
```

Time to mitigate does not improve, because both of its ends come from the monitoring clock. Most of the
remaining error is the 30 seconds between metric samples.

## How it works

1. **Clocks.** Bots repeat alerts and deploys in chat, so those events have two timestamps. The
   difference is the clock error plus the delivery delay. A chat copy can be late but never early, so
   the smallest difference is the best estimate. An average would count slow messages as clock error,
   and a test shows that. NTP prefers the sample with the least delay for the same reason.
2. **Duplicates.** Alerts are sent again every five minutes, and exports contain messages twice.
   Repeats become one line with a count.
3. **Numbers.** Impact starts at the first of two bad samples in a row and ends when errors are back
   under the limit. All three times count from the start of impact, not from the first alert.
4. **No names.** People become "responder 1". Sentences with words such as "fault" or "should have"
   are listed for rewording. The explanations are left for people to write.

## Limits

- It needs bots that post to chat. Without a shared event, the draft says the offset is unknown.
- With few shared events that all arrived late, the estimate is off by that delay. The worst case
  here was 110 seconds.
- A clock error is treated as constant during the incident.
- The deploy just before the impact is the right one in these invented incidents because I made them
  so. In real ones it is only a place to start.
- The list of blaming words is short and will miss things. Read the draft before sharing it.
- Do not average these times over months. [Incident Metrics in SRE](https://sre.google/resources/practices-and-processes/incident-metrics-in-sre/)
  explains why that misleads.

## Sources

- [Postmortem culture](https://sre.google/sre-book/postmortem-culture/), Google SRE book.
- [RFC 5905](https://www.rfc-editor.org/rfc/rfc5905), section 10: the NTP clock filter.
