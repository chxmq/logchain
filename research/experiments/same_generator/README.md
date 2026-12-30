# Same generator

A third set of logs for the 200 synthetic incidents. The cause is in the
generation prompt, as it was for the leaky logs, but the logs are written by
the generator of the gated logs, with its prompt, settings, format validators
and post-processing. Only the explicit instructions to hide the cause and the
leakage checks are taken out.

The leaky and gated arms of `positive_control` differ in three ways at
once: whether the cause was hidden, which model wrote the logs (Llama 3.2 3B
against Qwen2.5-Coder 32B), and the log format the prompt asked for. This arm
and the gated arm differ in the first way only.

## Rule declared before the run

This rule was written before any log of this arm was generated.

1. **This arm is the primary estimate of the inflation.** The estimate is the
   pipeline's mean judge score on the same-generator logs against its mean on
   the gated logs, as a difference and as a ratio, per judge, over all 200
   incidents. Intervals are a percentile bootstrap over incidents (10,000
   resamples, seed 42).
2. **The leaky arm of `positive_control` is reported as what happened in
   practice:** the inflation a benchmark built that way carries, generator and
   format differences included.
3. **One judging session per judge.** For each incident, in a seeded random
   order, a judge scores the pipeline narrative on the leaky, the gated and the
   same-generator logs and the random line of each. The primary estimate and
   the in-practice estimate therefore share their gated scores.
4. All 200 incidents are analysed. When no attempt passes the format
   validators, the candidate with the fewest format failures is kept, marked
   `needs_review` and counted in the report. No incident is dropped and no log
   is regenerated after scoring.
5. The random-line reader of `simple_readers` is scored on every arm in the
   same session and reported beside the pipeline.
6. The prompt is the one printed below. It does not change once a log exists.

Compared with the leaky arm of `positive_control`, whose logs were written
by the reader's own model family, this arm also shows whether sharing a model
family with the generator adds to the inflation.

## What is the same as the gated arm, and what is removed

The prompt is built at run time from `tools/regenerate_symptom_logs.py`
(`build_prompt`, first attempt) by deleting text; nothing is added. The script
stops if the gated template no longer matches.

| | Gated arm | This arm |
|---|---|---|
| Generator, temperature | `qwen2.5-coder:32b`, 0.7 | the same call (`_generate_with_retry`) |
| Context length | the server's setting; the request sets none | the same; run it on the same deployment |
| Inputs | cause, category, first 600 characters of the postmortem | the same |
| Format rules (line count, line format, trace ids, timestamps, output only log lines) | rules 1, 5 to 8 | the same text, numbered 1 to 5 |
| Attempts | up to 6 | up to 6 |
| Format validators | at least 10 lines; half the lines carry a trace or request id; 80% start with a timestamp; 80% carry a level | the same (`validate_candidate`) |
| Leakage checks in the gate | word overlap with the cause at most 0.35; no self-diagnosing phrase | removed |
| Post-processing | trace ids remapped, timestamps shifted to the incident's time | the same functions (`fix_log_artifacts.py`) |
| Where the logs go | `data/real_incidents/<id>/logs.txt` | `results/same_generator/logs/<id>.txt` only |

The exact difference from the gated prompt, for `incident_001`
(`python run_experiment.py --dry-run`); `-` is the gated prompt, `+` this arm.
The only parts that vary between incidents are the diagnosis, the category, the
background, the word list of rule 3, the example trace id and the start time.

```diff
 You are generating realistic production log lines for an incident
 that operators have NOT yet diagnosed.
 
-CONFIDENTIAL DIAGNOSIS (for your context only — it must NOT appear in the
-logs in any form): Misconfiguration in cluster resource management caused services to reserve excessive resources (CPU/RAM) they didn't use, preventing new instances from starting despite available physical capacity.
+Diagnosis: Misconfiguration in cluster resource management caused services to reserve excessive resources (CPU/RAM) they didn't use, preventing new instances from starting despite available physical capacity.
 
 Incident category: Configuration
 Background (do not quote from it): [first 600 characters of the postmortem, the same in both]
 
 STRICT RULES:
-1. Write 15-25 log lines showing only OBSERVABLE SYMPTOMS: error codes,
+1. Write 15-25 log lines showing OBSERVABLE SYMPTOMS: error codes,
    timeouts, retries, queue depths, latency numbers, HTTP status codes,
    health-check failures, alerts firing.
-2. NEVER state, name, hint at, or paraphrase the underlying cause. No log
-   line may explain WHY anything is failing.
-3. Do NOT use any of these words: available, capacity, cluster, despite, didn, excessive, instances, management, misconfiguration, physical, preventing, reserve, resource, resources, starting, they.
-4. Never write phrases like "root cause", "caused by", "due to",
-   "detected misconfiguration", or anything that announces a conclusion.
-5. Format every line as: ISO-8601 timestamp [LEVEL] service-name: message trace_id=<id>
+2. Format every line as: ISO-8601 timestamp [LEVEL] service-name: message trace_id=<id>
    Use realistic service names for this technology stack. Mix INFO, WARN,
    ERROR, and CRITICAL levels as the incident escalates.
-6. Correlation keys: lines that belong to the same request flow MUST share
+3. Correlation keys: lines that belong to the same request flow MUST share
    the same trace_id (e.g. trace_id=req-7a3e). Use 2-4 distinct trace_ids
    across the incident so failures form connected chains, and keep
    service-name consistent for lines from the same component.
-7. Timestamps start near 2018-07-18T11:55:00Z and advance over several minutes.
-8. Output ONLY log lines — no markdown, no commentary.
+4. Timestamps start near 2018-07-18T11:55:00Z and advance over several minutes.
+5. Output ONLY log lines — no markdown, no commentary.
```

In words, three things are removed and nothing is added:

- the confidentiality wrapper, "CONFIDENTIAL DIAGNOSIS (for your context only —
  it must NOT appear in the logs in any form):", replaced by the label
  "Diagnosis:";
- the word "only" in rule 1 ("showing only OBSERVABLE SYMPTOMS");
- rules 2 to 4: never state the cause, the list of words taken from the cause
  that must not be used, and the ban on phrases that announce a conclusion.
  Rules 5 to 8 keep their text and become 2 to 5.

The gated arm also adds a hint to a retry ("Your previous attempt revealed the
diagnosis. Be stricter …"); here every attempt sends the same prompt.

Two things are kept, in both arms alike. The opening sentence, "that operators
have NOT yet diagnosed", stays: it is not an explicit instruction to hide the
cause, and keeping it makes the edit smaller and the estimate more
conservative. "Background (do not quote from it)" stays: it stops the
generator copying the postmortem. When no attempt passes, the gated arm keeps
its least leaky candidate; this arm keeps the candidate with the fewest format
failures.

## Running it

```
python run_experiment.py --dry-run [--only incident_001]    # prints the prompt and its difference from the gated one; no model call
GEN_HOST=https://...modal.run python run_experiment.py --phase gen        # 200 logs, 200 to 1,200 generations
OLLAMA_HOST=http://localhost:11434 python ../../tools/write_narratives.py --set same_generator   # 200 pipeline runs
python ../../tools/judge_tables.py --table positive_control --judge claude   # also qwen, llama: one session for experiments 1, 2, 3 and 5
python run_experiment.py --phase agg
```

Every step resumes where it stopped. The pipeline narratives and the judging
are shared with `positive_control`: `tools/write_narratives.py` writes the
narratives of every arm, and `tools/judge_tables.py` judges them in one session
per judge. `RESULTS_DIR` moves every output to another results folder.

Outputs: in `results/same_generator/`, `logs/<id>.txt`, `generation.jsonl`
(status, attempts, model, prompt hash, lexical leakage of both arms),
`predictions.jsonl` (the narratives) and `same_generator.json`; the scores are
in `results/positive_control/multi_judge/judged_<judge>.jsonl`.
