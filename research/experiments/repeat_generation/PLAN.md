# Repeated generation of leaky logs: the plan, written before the run (29 December 2026)

**Question.** The 200 leaky logs were generated once, at temperature 0.7. Would
the main result change if they had been generated again?

**What is run.** For the 50 incidents of the withheld-cause control (a random
sample, seed 42), three new leaky logs each: the same writer (llama3.2:3b,
temperature 0.7) with the prompt that wrote the stored log of that incident,
rebuilt from the commit that added it. Seeds 1, 2 and 3. Every log is kept as it
comes; none is selected or repaired. The unchanged pipeline reads the 150 new
logs. One Claude Haiku 5.5 session scores five answers per incident in random
order: stored leaky, new 1, new 2, new 3, gated.

**What is reported.** For each of the four generations: mean E, mean score, the
gap to the gated logs with a 95% bootstrap interval over the 50 incidents, and
the ratio. The spread of one incident's score between generations, and the
standard error that this spread alone gives a mean over 200 incidents.

**How each outcome is read, fixed now.**

| Outcome | What the paper says |
|---|---|
| All three new gaps have an interval above 0, and lie inside the interval of the stored generation's gap | The result does not depend on one draw; the range is given |
| All three have an interval above 0, but one or more lies outside that interval | The effect holds in every draw, its size varies; the range is given |
| Some new gap has an interval that includes 0 | The result depends on the draw; this goes into the abstract |

**The result is reported whichever row it falls in.** One run. Only an incident
whose model call failed is run again.

**Differences from the stored run.** The stored leaky answers were made on a GPU
server and the new ones on a laptop, with the same Ollama version and model
file. Machine and token cap together move the mean of 200 gated answers by
-0.003 ([-0.009, 0.003]). The stored logs had no seed. One incident
(incident_072) is written from the wording of its cause at that time, which was
cut off; the score uses today's wording, as for the stored log.

**Not covered.** One judge (three since 29 December, see below), 50 incidents, and the leaky writer only: a new draw
of the gated or same-generator logs needs a 32B model on a GPU.

**Changed on 29 December 2026, before any log was generated or scored.**
- *Machine.* The new logs and their answers are made on a lab GPU machine
  (Quadro GV100, 32 GB) instead of the laptop, with the same Ollama version
  (0.40.19) and the same model file. Ten stored leaky logs are read again there
  first, to see how many answers come out word for word as stored. (Result: 4 of
  10, `results/repeat_generation/machine_check.jsonl`. Between the laptop and a
  GPU server it was 79 of 200 for the gated logs.)
- *Judges.* Llama-3.3-70B and Qwen3-32B score the same five answers per
  incident, on that machine. Each judge is read with the table above. When the
  judges fall into different rows, the paper says so.
