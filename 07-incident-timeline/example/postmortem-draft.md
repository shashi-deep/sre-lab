# Postmortem draft: checkout, 2026-11-03

Built from records. The numbers are computed; the explanations are for people to write.

Errors were above the limit from 17:13:31 to 17:34:01 UTC, with a peak of 50%.

| Measure | Value | From the start of impact until |
| --- | --- | --- |
| Time to detect | 2 min 29 s | the first alert or report |
| Time to mitigate | 20 min 30 s | errors under the limit |
| Time to resolve | 1 h 37 min 15 s | someone wrote `!resolved` |

## Timeline

Times are UTC on the chat clock.

| Time | After start | Event |
| --- | --- | --- |
| 16:49:00 | -24 min 31 s | deploy of search v88 finished |
| 17:10:12 | -3 min 19 s | deploy of checkout v142 finished |
| 17:13:31 | 0 min 00 s | **errors go above the limit** |
| 17:16:00 | 2 min 29 s | responder 1: customers cannot pay |
| 17:17:38 | 4 min 07 s | responder 3: responder 2 should have checked the payment errors first |
| 17:17:50 | 4 min 19 s | deploy of emails v17 finished |
| 17:19:09 | 5 min 38 s | alert HighErrorRate firing (sent 4 times) |
| 17:31:12 | 17 min 41 s | responder 2: rolling back checkout to v141 |
| 17:32:12 | 18 min 41 s | rollback of checkout v141 finished |
| 17:34:01 | 20 min 30 s | **errors are back under the limit** |
| 17:35:58 | 22 min 27 s | alert HighErrorRate cleared |
| 18:50:46 | 1 h 37 min 15 s | responder 1: fix is in v143, with a test |

## Possible trigger, to be confirmed

deploy of checkout v142 finished, 3 min 19 s before errors rose. Close in time is a lead,
not a proof.

## Questions for the review

- A person noticed before any alert did. What would have alerted sooner?
- Most of the impact came after detection. What slowed the mitigation down?
- If the change was the trigger, what let it reach every user at once?
- What went well, and where were we lucky?

## Wording to change before sharing

- 17:17:38 responder 2 should have checked the payment errors first

## Clock corrections

- monitoring: -213 s, from 2 events also seen in chat
- deploys: +283 s, from 4 events also seen in chat
