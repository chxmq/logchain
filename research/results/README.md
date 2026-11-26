# Pre-computed results

Outputs of every experiment on the frozen 250-incident benchmark
(200 gated synthetic-log + 50 real-log incidents, `incident_001`..`incident_250`).
Each folder is written by the script of the same name under
`research/experiments/` (or the script inside the folder), and every
aggregate can be re-derived from the per-incident files here without
calling a model again.

| Folder | What it holds |
|---|---|
| `frozen_predictions_250/` | Pipeline predictions and three-judge scores for all 250 incidents; `condition_c2.json` holds the real-vs-synthetic comparison |
| `conditions/` | Zero-shot, pipeline and pipeline+RAG generations and judgments (leave-one-out retrieval); `fold_split/` re-runs the comparison as 4-fold cross-validation |
| `positive_control/` | Leaky-vs-gated inflation: the original run, the single-session re-run (`single_session/`), the three-judge re-judging (`multi_judge/`) and the BCa summary (`inflation_summary.*`) |
| `withheld_cause/` | The control in which the generator never sees the root cause |
| `leakage_dose/` | Score vs evidence-explicitness dose response, and embedding-space separation |
| `cross_family/` | Same-family generator control |
| `multi_judge_validation/` | Per-judge RCA accuracy |
| `human_eval/` | Agreement between the LLM judges and three external raters |
| `rcaeval/` | Judge-free localization on 361 RCAEval cases, and per-case evidence explicitness |
| `parser_accuracy/` | BERTScore against LogHub ground truth, and the provenance of every correlation edge |
| `noise_sensitivity/` | Self-retrieval under knowledge-base contamination |
| `provider_tier.json` | Top-five vs long-tail organizations, within and across strata |

The conditions table regenerates with
`research/experiments/rag_real_world/run_conditions.py --only agg`.

Two data notes:

- **Real-log stratum.** Incidents 002, 003, 011 and 012 were found to carry
  answer-conditioned synthetic logs (E = 0.46-1.00) rather than published
  telemetry. They were replaced with four documented incidents whose
  postmortems publish verbatim logs, so the stratum stays at 50. Six ground
  truths that had been truncated at markdown links were repaired from their
  source postmortems, and every judge re-scored them.
- **Llama-3.3-70B zero-shot arm.** Its generations stopped at a provider rate
  limit after incidents 001-116, and the hosted model has since been retired,
  so that arm covers 116 incidents. Unscored incidents are excluded from
  every denominator rather than counted as zero.
