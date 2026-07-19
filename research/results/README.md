# Pre-computed results

Final outputs of the evaluation on the frozen 250-incident corpus
(200 synthetic-log + 50 real-log incidents, incident_001..incident_250),
July 2026 run: exp05 KB noise sensitivity, exp06 full-coverage BERTScore,
exp07 multi-judge RCA, exp08 zero-shot/baseline/RAG (leave-one-out
retrieval, with per-incident distances), exp10 RCAEval real-log
evaluation, exp11 positive control (leakage inflation), exp12
cross-family control.

The frozen source of truth for the headline numbers is
research/results/frozen_predictions_250/ (condition_c2.json,
judgments.jsonl) and research/results/conditions/
(table7_conditions.json, judged_*.jsonl). Table 7 regenerates via
`research/experiments/rag_real_world/run_conditions.py --only agg`.

exp08's groq judge was healed from an initial quota-truncated n=72 to
n=246/250 complete triples (the remaining 4 are parser failures on
malformed logs, not quota; noted in the analysis as pipeline failures).
If a fresh Groq key is ever needed to close that last gap, rerun
research/tools/orchestration/exp08_groq_heal_loop.sh, then
analyze_results.py, then refresh this snapshot.

The original leakage-era outputs live in archive/results_v1/ — they are
the pre-repair baseline for the leakage-quantification analysis and
must never be overwritten or regenerated.

Night repair, 2026-07-12: incidents 002/003/011/012 (previously
logs_available: true) were found to carry fabricated answer-bearing
synthetic logs (E = 0.46-1.00); they were relabeled into the gated
synthetic stratum, regenerated symptom-only (qwen2.5-coder:32b, gate
E <= 0.35), and re-judged. Real stratum 50 -> 46, synthetic 200 -> 204.
Pre-repair snapshots of every touched artifact live in
night_repair/backups/; the four incidents' RAG-arm records are unscored
under the qwen judge (Modal credit exhausted mid-run).
