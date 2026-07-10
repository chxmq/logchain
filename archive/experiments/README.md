# Archived experiments (superseded)

Retired during the July 2026 cleanup. Kept for provenance; `run_all.py`
no longer runs them. Do not delete: earlier project notes cited them,
and the retirement rationale is part of the project's history.

| Folder | What it measured | Why retired |
|---|---|---|
| `scalability` | O(n) growth of DAG construction | A hash-map join being O(n) is a property, not a finding worth a dedicated table. |
| `baseline_comparison` | LogChain vs simple-LLM on 20 scenarios | Superseded by `rag_real_world`, which runs the same comparison as a proper three-arm design (zero-shot / pipeline / RAG) with per-judge exclusion accounting, checkpointing, and the full incident corpus. Also predates the leakage repair (v1 logs), so its accuracy numbers measure leakage. |
| `doc_ablation` | +4.8pp from documentation context | Ran on leaky v1 logs; effect size is within the inflation noise quantified by `positive_control`. Never re-run on the repaired dataset because the RAG analysis (`rag_real_world`) covers the knowledge-context question with a cleaner design. |
