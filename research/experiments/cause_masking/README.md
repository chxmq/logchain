# Cause masking

How much of the leaky-minus-gated score gap is carried by the cause's own
words? The 200 leaky logs of the positive control are altered in two ways, the
pipeline and the three line readers are run on each, and the same judge scores
the result. Nothing else about the logs changes. A control masks about as many other
words instead (last section).

| Arm | What is done to every leaky log |
|---|---|
| words masked | each content word of the documented root cause (the set `check_log_leakage.content_words` gives, the set E counts) is replaced by `[redacted]`; whole words, case-insensitive, matched on the same maximal letter runs of 4 or more letters E reads; nothing else changes, but a service name, an id or a level that holds such a word changes with it |
| lines removed | every line that holds at least one such word is deleted |

E of both masked sets is checked to be 0 by `run_experiment.py --phase mask`,
which stops otherwise. A cause word that is also a level word (for example
`critical`) is masked like any other, because E of the masked logs would not be 0
otherwise; `masking.json` counts them. When every line of a log holds a cause
word, the log is empty and the pipeline answers "Insufficient logs"; the count
of such incidents is in `masking.json`.

## Steps

Outputs are written under `research/results/cause_masking/` (or `RESULTS_DIR`).

```bash
export RESULTS_DIR=research/results OLLAMA_HOST=http://localhost:11434 PARSE_TIMEOUT=1800 OLLAMA_PARSE_MAX_TOKENS=3072
python research/experiments/cause_masking/run_experiment.py --phase mask          # logs_masked_words.jsonl, logs_masked_lines.jsonl, masking.json
python research/tools/write_narratives.py --set masked_words                      # predictions_masked_words.jsonl (llama3.2:3b, temperature 0, seed 42)
python research/tools/write_narratives.py --set masked_lines                      # predictions_masked_lines.jsonl
python research/tools/judge_tables.py --table cause_masking --judge claude       # judged_claude.jsonl (needs ANTHROPIC_API_KEY)
python research/experiments/cause_masking/run_experiment.py --phase agg           # cause_masking.json
```

Each step is resumable. The judging session scores, for each incident in a
seeded random order and with a seeded random order of its eight texts, the
pipeline narrative and the random, highest-severity and top-content line of
both masked versions, with the same judge, prompt and score parsing as every
other table. The leaky and gated scores of the same 200 incidents are the ones
already stored in `positive_control/multi_judge/judged_claude.jsonl`; they are
not scored again.

## Analysis

For every reader, over the 200 incidents: the mean score on the leaky, masked
and gated logs; the paired differences leaky minus masked and masked minus
gated; and the share of the leaky-minus-gated gap a masking removes,
(leaky - masked) / (leaky - gated), the ratio of means. Intervals are
percentile bootstraps over incidents (10,000 resamples, seed 42), paired. Also
the Spearman correlation of E of the original leaky log with the masked score,
and the number of incidents with no stored prediction, an empty narrative, a
parse error or no line in the log, per arm.

## Reading the result

If a masked score stays far above the gated score, something other than the
cause's own words keeps the leak: the words that remain still point to the
cause (synonyms, the named component, the symptom chain), or the log format of
the leaky arm differs from the gated one. The masking cannot tell these apart.
Lines removed also changes how much of the log is left, so the pipeline's drop
on that arm mixes lost evidence with lost cause words.

## Control: other words masked

`other_words_control.py` asks whether the score falls because the answer is gone
or because about 21 words per log were blanked. In each leaky log it masks about
as many *other* words, chosen to occur about as often, and leaves the cause's
words in place (the number is equal in 183 of the 200 logs, smaller in 12, by 33 at most, and larger in 5, by 2 at most). Three judges score four narratives per incident in one session: leaky,
gated, cause's words masked, other words masked. `other_words_plan.md` was
written before the run and says how each outcome is read. Line deletion has no
such control, because in 27 logs every line holds a cause word.

```bash
python research/experiments/cause_masking/other_words_control.py --phase mask     # logs_masked_other.jsonl; no model is called
python research/experiments/cause_masking/other_words_control.py --phase run      # predictions_masked_other.jsonl (llama3.2:3b)
python research/experiments/cause_masking/other_words_control.py --phase judge --judge claude    # also llama, qwen
python research/experiments/cause_masking/other_words_control.py --phase agg      # masking_control.json
```
