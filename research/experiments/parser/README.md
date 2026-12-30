# Parser

How well the LLM parser structures raw log lines, and what it costs.

| Script | What it does |
|--------|--------------|
| `run_experiment.py` | Field-level exact match on LogHub BGL and HDFS |
| `bertscore_eval.py` | Coverage (share of lines the model parsed itself) and fidelity (BERTScore F1 and exact match on those entries), reported as two numbers. Lines without an entry are tried again each time it is started; `coverage_by_attempt.json` holds the coverage after each try. `--report-only` re-scores the stored pairs and needs the LogHub files and `bert-score`, but no model server |
| `edge_provenance.py` | Which correlation key builds each chain edge on the 250-incident benchmark |
| `latency_profiling.py` | Time spent in parsing (one line, and per line in a batch of 16 HDFS lines), retrieval (embedding one query and searching a test collection) and graph construction (three entries without keys) |

The committed outputs are in `research/results/parser/`.
