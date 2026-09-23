# LogChain Experiments

Each folder contains `run_experiment.py` + `data/` outputs. Every reported
number traces to one of these scripts and is reproducible by rerunning it.
Retired experiments live in the repo-root `archive/experiments/` (see its
README for why).

## Run

```bash
python research/run_all.py            # everything, in order
cd research/experiments/multi_judge_validation && python run_experiment.py --judge all
```

## Experiments → findings

| Folder | Experiment | What it measures |
|--------|------------|------------------|
| `batch_inference/` | Batch parsing throughput | Throughput scaling across batch sizes |
| `noise_sensitivity/` | KB noise / retrieval under contamination | Self-retrieval accuracy under decoy contamination; whether retrieval evaluation itself is leakage-sensitive |
| `parser_accuracy/` | Full-coverage parsing quality (`bertscore_eval.py`) | BERTScore F1 against LogHub BGL+HDFS, every parsed entry |
| `multi_judge_validation/` | Honest RCA accuracy, 3 judge families | Mean similarity, inter-judge agreement, real-log vs symptom-only stratification |
| `rag_real_world/` | Zero-shot vs pipeline vs RAG | Pipeline vs larger zero-shot models; retrieval-augmentation effect on RCA accuracy |
| `latency_profiling/` | End-to-end latency breakdown | Where wall-clock time goes across pipeline stages |
| `rcaeval/` | Real-log structural validation (no LLM) | Exact-match localization accuracy on the public RCAEval benchmark, by fault class |
| `positive_control/` | Leakage positive control | Score inflation between answer-leaking and symptom-only logs on identical incidents |
| `cross_family/` | Second-order (stylistic) leakage control | Same-family vs cross-family log generation, checked for a residual leakage signal |
| `withheld_cause/` | Withheld-cause control | Logs regenerated from a context that never contains the root cause, vs. the instructed-withholding gated logs (upper bound on residual leakage) |
| `positive_control/run_multi_judge.py` | Positive control under every judge | The same leaky/gated narratives judged by all three judge families in one interleaved session; `analyze_inflation.py` gives percentile + BCa CIs |
| `rag_real_world/fold_split_reanalysis.py` | Pilot protocol at full scale | RAG effect under the pilot's 75/25 split (as 4-fold CV) vs. leave-one-out |
| `rcaeval/evidence_explicitness.py` | Evidence explicitness on RCAEval | Per-case E from the raw telemetry (read from the Zenodo zips) and its relation to fault class and accuracy |
| `parser_accuracy/edge_provenance.py` | Correlation-edge provenance | Share of chain edges built on identifiers vs. the component fallback; in-domain component accuracy |

## Dataset

- `research/data/real_incidents/` — real production incidents from public
  postmortems (real-log stratum grows via the miners in `research/tools/`;
  target 250 total / 50 real-log)
- `research/data/loghub/` — BGL + HDFS samples (2000 lines each)
- `research/data/rcaeval/` — RCAEval RE datasets (re-download via Zenodo, see its README)

## Requirements

Python 3.12+, `uv`; Ollama (local or `OLLAMA_HOST` to Modal) with
`llama3.2:3b` (+ `qwen3:32b` for the qwen judge); `OPENAI_API_KEY` /
`GROQ_API_KEY` in `.env` for the gpt/groq judges.
