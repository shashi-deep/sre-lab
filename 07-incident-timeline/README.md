# 07 Incident timeline

This merges alerts, deploys, metrics and chat from an incident into one timeline and writes a blameless
postmortem draft. When the clocks of those systems disagree by a few minutes, a timeline sorted by timestamp has
the wrong order, wrong response times and the wrong suspected cause. The tool estimates and corrects the clock
errors first.

## Run it

```
uv run python 07-incident-timeline/demo.py         # a few seconds
uv run pytest 07-incident-timeline
cd 07-incident-timeline && uv run python timeline.py example
```

[example](example) holds one incident as JSON, and the [draft](example/postmortem-draft.md) made from it.

## Result

All incidents are synthetic, so the truth is known. In the example, the raw records say that the team reacted
before the problem began, and they point at the wrong deploy:

```
  time to detect: -1 min 04 s
  trigger: deploy of emails v17 finished
  truth: 2 min 40 s, checkout v142
```

After correction, the same records give:

```
| Time to detect | 2 min 29 s | the first alert or report |
| Time to mitigate | 20 min 30 s | errors under the limit |
| Time to resolve | 1 h 37 min 15 s | someone wrote `!resolved` |

deploy of checkout v142 finished, 3 min 19 s before errors rose. Close in time is a lead,
not a proof.

- monitoring: -213 s, from 2 events also seen in chat
- deploys: +283 s, from 4 events also seen in chat
```

Over 300 synthetic incidents, with clocks wrong by up to 4 minutes (monitoring) and 6 (deploys):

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

1. Clocks: bots repeat alerts and deploys in chat, so those events have two timestamps. The difference is the
   clock error plus the delivery delay. A chat copy can be late but never early, so the smallest difference is
   the best estimate. An average would count slow messages as clock error, and a test shows that. NTP prefers
   the sample with the least delay for the same reason.
2. Duplicates: alerts are sent again every five minutes and become one line with a count. A message that the
   export contains twice becomes one line.
3. Numbers: impact starts at the first of two bad samples in a row and ends when errors are back under the
   limit. All three times count from the start of impact, not from the first alert.
4. Names: people who wrote in the chat become "responder 1" and so on. Sentences with words such as "fault" or
   "should have" are listed for rewording. The explanations are left for people to write.

## Limits

- It needs bots that post to chat. Without a shared event, the draft says that the offset is unknown.
- With few shared events that all arrived late, the estimate is off by that delay. The worst case here was 110
  seconds.
- A clock error is treated as constant during the incident.
- Every record in the folder is assumed to belong to the incident. An alert that clears and fires again is
  shown once, at its first time.
- The deploy just before the impact is the right one because the synthetic incidents were built that way. In a
  real incident it is only a place to start.
- Someone who is mentioned but never wrote in the chat keeps their name, and the list of blaming words is short.
  Read the draft before sharing it.
- Do not average these times over months. [Incident Metrics in SRE](https://sre.google/resources/practices-and-processes/incident-metrics-in-sre/)
  explains why that misleads.

## Sources

- [Postmortem culture](https://sre.google/sre-book/postmortem-culture/), Google SRE book.
- [RFC 5905](https://www.rfc-editor.org/rfc/rfc5905), section 10: the NTP clock filter.
