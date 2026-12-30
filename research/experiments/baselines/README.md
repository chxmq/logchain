# Baselines

Compares three conditions on the same incidents: zero-shot RCA by each
judge's own model, the LogChain pipeline, and the pipeline with a retrieved
neighbour (RAG, leave-one-out). The neighbour is the most similar *other* incident;
the search ignores dates, so it can be a later one (52 of the 103 pairs in which
both dates are known), although the prompt calls it a past incident.

```bash
python run_experiment.py --judge all                  # per-judge comparison, data/rag_comparison_<judge>.json
python run_conditions.py                              # all 250 incidents, cross-judged (--only carry|gen|judge|agg, --judge)
python fold_split_reanalysis.py --phase embed|gen|judge|agg   # the RAG comparison as 4-fold cross-validation
```

`run_conditions.py` takes the pipeline narratives and their retrieval
re-articulations from `tools/write_narratives.py` (`--set gated`, `--set rag`)
and generates only the zero-shot answers. `enrich_with_companies.py` adds
organization names to a comparison file of `run_experiment.py`.
The committed outputs are in `research/results/baselines/`.
