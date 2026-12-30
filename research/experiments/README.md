# LogChain Experiments

One folder per experiment, listed below. Each holds its scripts and a git-ignored `data/` folder for run output; the
outputs the paper's numbers are built on are committed under
`research/results/` in a folder of the same name.

## Run

```bash
python research/run_all.py --list-only   # the sixteen experiments
python research/run_all.py               # run them (see its docstring for those with their own steps)
cd research/experiments/accuracy && python run_experiment.py --judge all
```

Two tools serve every experiment that compares arms. `tools/write_narratives.py
--set gated|leaky|same_generator|repeat|masked_words|masked_lines|rag` runs the pipeline over a set of
logs and stores each narrative in full, with its parse errors and the Ollama
version and model digest that wrote it. `tools/judge_tables.py --table
positive_control|accuracy|human_evaluation|same_family|repeat|cause_masking --judge
claude|qwen|llama` scores every text of an incident in one session, in a seeded
random order, and stores the model name each response returned. Both write
under `RESULTS_DIR`, which must be set: give a run a results folder of its own,
beside the committed one. Most run scripts read it too and use their `data/`
folder without it. The run scripts of `accuracy`, `baselines` and `parser`
always write to `data/`, those of `withheld_cause` and `outside_datasets`
always to `research/results/`. To repeat an aggregation from the committed
outputs, set `RESULTS_DIR=$PWD/research/results`.

### The main result, step by step

The scores on the leaky, the gated and the same-generator logs, from the
repository root:

```bash
export RESULTS_DIR=$HOME/logchain-results
cp -R research/results $RESULTS_DIR        # every step skips what is already stored
export OLLAMA_HOST=http://localhost:11434 PARSE_TIMEOUT=1800 OLLAMA_PARSE_MAX_TOKENS=3072
rm $RESULTS_DIR/{accuracy,positive_control,same_generator}/predictions.jsonl $RESULTS_DIR/positive_control/multi_judge/judged_*.jsonl
for s in gated leaky same_generator; do python research/tools/write_narratives.py --set $s; done                              # 650 pipeline runs, llama3.2:3b
for j in claude qwen llama; do python research/tools/judge_tables.py --table positive_control --judge $j; done                # every arm and reader of 200 incidents
python research/experiments/positive_control/analyze_inflation.py          # 3.70 times under Claude Haiku 5.5
python research/experiments/same_generator/run_experiment.py --phase agg   # the same with the writer held fixed
```

Without the `rm` line only the last two commands do anything, and they give the
stored files again.

## Experiments

| Folder | Experiment | What it measures |
|--------|------------|------------------|
| `positive_control/` | Positive control | Score inflation between leaky (answer-conditioned) and gated (symptom-only) logs on identical incidents. `run_multi_judge.py` judges every arm and every reader with all three judge families in one interleaved session (the `positive_control` table of `tools/judge_tables.py`); `analyze_inflation.py` gives percentile and BCa intervals for every reader; `compute_dose_response.py` and `compute_embedding_separation.py` relate the inflation to evidence explicitness |
| `simple_readers/` | Simple readers | Three line extractors that do no reasoning, on the same leaky/gated pairs |
| `larger_readers/` | Larger readers | Zero-shot Claude (Haiku 5.5) and Llama-3.3-70B (open weights) on the same leaky/gated pairs |
| `self_retrieval/` | Self-retrieval | Knowledge-base self-retrieval accuracy under decoy contamination, the 200 paired incidents queried with their gated and with their leaky logs |
| `same_generator/` | Same generator | Answer-conditioned logs from the gated arm's generator: the primary estimate of the inflation |
| `withheld_cause/` | Withheld cause | Logs regenerated from a filtered context without the documented root cause (in two of the 50 a sentence that hints at it passed the filter), against the gated logs, whose writer saw the cause and had to hide it: does a difference remain after the gate |
| `same_family/` | Same family | Same-family vs cross-family log generation, checked for a residual stylistic leakage signal |
| `accuracy/` | Accuracy | Pipeline RCA accuracy on the gated benchmark under three judge families: mean similarity, inter-judge agreement, real-log vs synthetic-log strata |
| `baselines/` | Baselines | Zero-shot vs pipeline vs pipeline+RAG (`run_conditions.py`); `fold_split_reanalysis.py` repeats the RAG comparison as 4-fold cross-validation instead of leave-one-out |
| `rcaeval/` | RCAEval | Judge-free localization accuracy on the public RCAEval benchmark by fault class; `evidence_explicitness.py` computes per-case E from the raw telemetry. Names are compared without regard to case, a mention is the service's name anywhere in the first 500 characters of a message, and the second copy of one run in RE2-OB is left out |
| `human_evaluation/` | Human evaluation | Three raters on 50 incidents: the rating sheets, the answer key, and `analyze_human_eval.py` (agreement among raters and with the LLM judges) and `judge_vs_rater_agreement.py` (rater-to-rater against judge-to-rater agreement, with an incident bootstrap interval; also without the retrieval texts, which a rater could recognize, and the four incidents whose sheets show another cause than `ground_truth.json`; and what each band of judge scores means in the raters' terms) |
| `cause_masking/` | Cause masking | The leaky logs with the documented cause's own words masked, and with the lines holding them deleted: the share of the leaky-minus-gated gap that the cause's wording carries. `other_words_control.py` masks about as many other words instead (plan: `other_words_plan.md`) |
| `repeat_generation/` | Repeated generation | Three new draws of the leaky logs of 50 incidents, read and judged like the stored ones: does the gap depend on one draw? (plan: `PLAN.md`) |
| `meaning_check/` | Meaning check | Claude Haiku 5.5 asked whether a log states its cause in other words, with the cause of another incident as a false-alarm control (plan: `PLAN.md`). It said yes for under a third of the leaky logs, so by its plan nothing is concluded from it |
| `outside_datasets/` | Outside datasets | The evidence audit (E, the 0.35 gate, banned phrases, a shuffled-pairing baseline) on SLS-Bench and CloudAnoBench, whose logs a language model wrote from a known answer, next to the leaky, gated and real logs; downloads and definitions in its README |
| `parser/` | Parser | Parsing accuracy on LogHub BGL and HDFS (`run_experiment.py`, `bertscore_eval.py`), the provenance of every correlation edge (`edge_provenance.py`) and the end-to-end latency breakdown (`latency_profiling.py`) |

## Dataset

- `research/data/real_incidents/` — real incidents from public
  postmortems: 250 records, 50 of them with their real published logs. Its
  README and `corpus_notes.json` list the known flaws; `tools/corpus_checks.py`
  repeats the main result without them
- `research/data/loghub/` — BGL + HDFS samples (2000 lines each), fetched by
  the parser experiment on its first run
- `research/data/rcaeval/` — RCAEval RE datasets (manual download from Zenodo, see its README)

## Requirements

Python 3.11 to 3.13 and `uv` (`uv sync` installs the packages). Three scripts
need one more: `uv run --with bert-score` for `parser/bertscore_eval.py`, `--with
beautifulsoup4` for `manage.py collect` and two of the miners, and `uvx modal` for
`tools/modal_ollama_server.py`.

Ollama with `llama3.2:3b`, and `nomic-embed-text` for the retrieval
experiments. Set `OLLAMA_HOST=http://localhost:11434` for an Ollama of your own:
without it most scripts look at port 11435, where `./app/run.sh dev` publishes
its model server.

The Claude judge and reader take `ANTHROPIC_API_KEY` from the environment
(`CLAUDE_MODEL` overrides the model id). The other two judges are Ollama servers
with `qwen3:32b` and `llama3.3:70b` (`QWEN_HOST`, `LLAMA_HOST`; `OLLAMA_HOST` when
unset), and new gated-style logs need `qwen2.5-coder:32b` (`GEN_HOST`).

## Other tools

`tools/e_strata.py` and `tools/provider_tier.py` write two files of
`results/accuracy/`; `tools/judge_replay_gate.py` re-scores 20 stored rows to see
whether a judge has drifted; `tools/ollama_auth_proxy.py` adds the credentials of
a protected Modal endpoint to Ollama requests.
