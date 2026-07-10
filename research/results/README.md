# Pre-computed results

Final outputs of the evaluation on the frozen 250-incident corpus
(200 gated symptom-only synthetic + 50 real-log), July 2026 run:
exp05 KB noise sensitivity, exp06 full-coverage BERTScore, exp07
multi-judge RCA, exp08 zero-shot/baseline/RAG (leave-one-out retrieval,
with per-incident distances), exp10 RCAEval real-log evaluation, exp11
positive control (leakage inflation), exp12 cross-family control.
Regenerate with the scripts in research/experiments/; statistics with
research/tools/analyze_results.py.

exp08's groq judge was healed from an initial quota-truncated n=72 to
n=246/250 complete triples (the remaining 4 are parser failures on
malformed logs, not quota; noted in the analysis as pipeline failures).
If a fresh Groq key is ever needed to close that last gap, rerun
research/tools/orchestration/exp08_groq_heal_loop.sh, then
analyze_results.py, then refresh this snapshot.

The original leakage-era outputs live in archive/results_v1/ — they are
the pre-repair baseline for the leakage-quantification analysis and
must never be overwritten or regenerated.
