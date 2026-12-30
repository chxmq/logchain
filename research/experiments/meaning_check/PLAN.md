# Meaning check: the plan, written before the run (29 December 2026)

**Question.** E counts words, so it misses a cause that a log states in other
words. How many gated logs state their cause in other words, and does the main
result depend on them?

**What is run.** Claude Haiku 5.5 (thinking off, low effort, as in the judging)
gets one log and one documented cause. It answers YES, PARTLY or NO to "does any
line of the log state this cause, in the same words or in other words?" and
copies the line. A script checks that the line is in the log; a YES without such
a line does not count. 850 calls in one session, in random order:

| Logs | Number | Cause shown |
|---|---|---|
| leaky, same-generator, gated | 200 each | the incident's own |
| real | 50 | the incident's own |
| gated, false-alarm control | 200 | that of another incident of the same category |

**What is reported.** The share of YES, and of YES or PARTLY, for each set with
a 95% bootstrap interval over incidents; the paired difference between gated
logs with their own cause and with another cause; the leaky-minus-gated gap of
the three judges without the incidents whose gated log was flagged.

**How each outcome is read, fixed now.**

| Outcome | What the paper says |
|---|---|
| YES on fewer than half of the leaky logs | The check is not sensitive enough; nothing is concluded from it |
| Gated with own cause minus gated with another cause: the interval includes 0 | The check finds no more statements of the cause in gated logs than chance allows |
| The interval is above 0 | The word gate misses that share of logs; the number is given |
| The gap without the flagged incidents keeps an interval above 0 for all three judges | The main result does not rest on the word measure |
| It does not for some judge | The main claim is weakened, in the abstract too |

**The result is reported whichever row it falls in.** One run. Only calls that
fail or cannot be read are repeated.

**Limits, stated in advance.** One model, which is also a judge and a reader in
this study. No person labelled the logs.
