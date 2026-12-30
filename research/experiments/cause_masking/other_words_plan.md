# Masking control: the plan, written before the run (24 December 2026)

**Question.** Masking the cause's words in the 200 leaky logs removed 64.0% of
the gap to the gated logs. Did the score fall because the answer was gone, or
because 21 words per log were blanked?

**What is run.** The same 200 leaky logs. In each, as many *other* words are
replaced by `[redacted]` as the cause-word arm replaced. The words are matched
on how often they occur in the log, ties broken by seed 42. The cause's words
stay, so E does not change (checked). Level words and other forms of the
cause's words are left alone. Then the unchanged pipeline (llama3.2:3b,
temperature 0, seed 42), and one Claude Haiku 5.5 session that scores four
texts per incident in random order: leaky, gated, cause-masked, other-masked.

**Main result.** Mean score on other-masked logs minus mean score on
cause-masked logs, paired over 200 incidents, with a 95% bootstrap interval.

**How each outcome is read, fixed now.**

| Outcome | What the paper says |
|---|---|
| The interval is above 0, and other words remove less than half of the share that the cause's words remove | Most of the drop comes from the cause's words |
| The interval is above 0, but other words remove half of that share or more | Both the cause's words and damage to the log lower the score; both shares are given |
| The interval includes 0 | Masking cannot be told apart from damage to the log; the 64% claim is withdrawn |

**The result is reported whichever row it falls in.** One run, no second try
with another seed. If a run breaks, the missing incidents are run again.

**Machine (added 28 December 2026, before the run).** The cause-masked arm
ran on two machines: the first 51 incidents on the laptop, the other 149 on a
GPU server. The control runs on the laptop only (changed on 29 December, see below), with the same Ollama version
and model file, and takes about 3 hours there. The second run of the 200 gated
logs, which changes both machine and token cap, moves the mean score by -0.003
([-0.009, 0.003]), so the machine cannot carry an effect of the size this test
looks for. The 51 incidents that both arms ran on the laptop are also reported
on their own.

**Not covered.** One judge (three since 29 December, see below). Line deletion has no such control, because in 27
logs every line holds a cause word.

**Changed on 29 December 2026, before anything was scored.** Llama-3.3-70B and
Qwen3-32B score the same four texts per incident, on a lab GPU machine. Each
judge is read with the table above. When the judges fall into different rows,
the paper says so. The narratives still come from the laptop only.

**Changed on 29 December 2026 at 05:10, before anything was scored.** The
laptop was overloaded, so the control now runs on the same kind of machine as
the arm it is compared with, incident by incident: the first 51 on the laptop
(done), the other 149 on a GPU server. That is where the cause-masked arm ran
them. Two more incidents that the laptop had finished (056 and 057) are set
aside and run again on the GPU server. Same Ollama version, same model file.

**incident_165 (added 29 December 2026, before anything was scored).** The
narrative call for this incident hit its 120-second limit five times on the GPU
server and once on the laptop, because the model did not stop writing. As
planned for a broken run, the same command was started again; every try is
listed in predictions_masked_other_failures.jsonl.
