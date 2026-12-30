# Pre-computed results

Outputs of every experiment on the frozen 250-incident benchmark
(200 gated synthetic-log + 50 real-log incidents, `incident_001`..`incident_250`).
Each folder holds the outputs of the experiment of the same name under
`research/experiments/`, and the aggregates can be re-derived from the
per-incident files here without calling a model again. Three cannot:
`parser/coverage_by_attempt.json` was counted from run logs that are not kept,
`parser/latency_breakdown.json` holds means only, and BERTScore needs the LogHub
files and a model from Hugging Face. `research/tools/make_paper_numbers.py`
collects the paper's numbers from this folder.

The files here hold logs and texts of the benchmark and carry its license, see
`research/data/real_incidents/LICENSE`. Two of them quote other datasets:
`parser/parse_pairs_{BGL,HDFS}.jsonl` hold raw lines of LogHub (its notice is in
`parser/LICENSE-loghub.txt`), and `outside_datasets/outside_datasets.json` holds
44 scenario names and descriptions of CloudAnoBench (CC BY 4.0).

`tests.csv` lists every significance test of the paper with its comparison, sample
size, estimate, raw p and Holm-corrected p. `make_paper_numbers.py` writes it.

| Folder | What it holds |
|---|---|
| `positive_control/` | Leaky-vs-gated inflation: the pipeline narratives on the leaky logs (`predictions.jsonl`), the three-judge sessions over every arm and reader (`multi_judge/`) and the BCa summary for all readers (`inflation_summary.*`); score vs evidence-explicitness dose response (`dose_response.json`) and embedding-space separation (`embedding_separation.json`) |
| `simple_readers/` | The lines the three extractors return on the same leaky/gated pairs, with a separate Claude session kept as a repeat (random line 5.64 times there, 4.91 in the paper's session). The paper's scores of all six readers are in `positive_control/multi_judge/` |
| `larger_readers/` | The answers of zero-shot Claude and Llama-3.3-70B on the same pairs (the score fields are empty; the scores are in `positive_control/multi_judge/`) |
| `self_retrieval/` | Self-retrieval under knowledge-base contamination, on the gated logs (`noise_sensitivity.json`) and on the leaky logs (`noise_sensitivity_leaky.json`) |
| `same_generator/` | The answer-conditioned logs written by the gated arm's generator, their pipeline narratives and the paired statistics (`same_generator.json`); the scores are in `positive_control/multi_judge/` |
| `withheld_cause/` | The control in which the generator is not shown the documented root cause: its 50 logs (`logs/`), narratives and scores. The Llama and Qwen scores were stored without a model name; they are Llama-3.3-70B (`llama3.3:70b`) and Qwen3-32B (`qwen3:32b`) in Ollama |
| `cause_masking/` | The leaky logs with the cause's words masked and with the lines holding them removed, the pipeline narratives on both, the Claude scores and the paired statistics (`cause_masking.json`); the control with about as many other words masked, scored by three judges (`control_judged_<judge>.jsonl`, `masking_control.json`) |
| `repeat_generation/` | Three new draws of the leaky logs of 50 incidents, their narratives, the scores of three judges and the gap of each draw (`repeat_generation.json`). `machine_check.jsonl` holds ten stored logs that were read again on that machine first: 4 of the 10 answers are the stored ones word for word. The prompt of `incident_072` holds an older wording of its cause that was cut off; the score uses the present wording, as for the stored log |
| `meaning_check/` | 850 answers of Claude Haiku 5.5 to "does a line of this log state this cause?" and their summary. An answer counts when its quote, at least 10 characters long, is in the log. "Yes or partly" is 7.5 points [3.5, 12.0] more frequent for a gated log and its own cause than for the same log and another incident's cause |
| `corpus_checks/` | Repeated outages and flawed records among the 250 and the main result without them (`corpus_checks.json`); the 50 real excerpts compared line by line with their public pages (`real_excerpts.json`) |
| `same_family/` | Same-family generator control: its 50 logs (`logs/`), narratives and scores |
| `accuracy/` | Pipeline predictions and three-judge scores for all 250 incidents; `condition_c2.json` holds the real-vs-synthetic comparison; `provider_tier.json` compares the five most frequent organizations with the long tail; `generation_variance.json` is the score change between two pipeline runs |
| `baselines/` | Zero-shot, pipeline and pipeline+RAG generations and judgments (leave-one-out retrieval); `fold_split/` re-runs the comparison as 4-fold cross-validation: the 54 incidents whose neighbour changes are rewritten and scored twice, with the old neighbour (to see the drift) and with the new one; the other 196 keep their stored score |
| `rcaeval/` | Judge-free localization on 360 RCAEval cases, and per-case evidence explicitness |
| `human_evaluation/` | Agreement among three external raters, and between them and the LLM judges (`judged_<judge>.jsonl`: each judge's scores of the 150 texts the raters read); `judge_vs_rater_agreement.json` holds the rater-to-rater against judge-to-rater comparison, on all 150 texts and on the 92 without a known flaw, and what each band of judge scores means in the raters' terms. The rated texts come from an earlier run of the three methods, whose zero-shot reader was GPT-4o-mini; that run is not kept here, and the rating sheets hold every rated text in full |
| `outside_datasets/` | E of SLS-Bench and CloudAnoBench items against their documented causes, with the shuffled-pairing baseline, per item (`per_item_E.csv`) and as empirical distributions (`ecdf.csv`) beside this benchmark's arms |
| `parser/` | Each LogHub line with the parser's answer (`parse_pairs_*.jsonl`), BERTScore against LogHub ground truth, the parser's coverage after each attempt, and the provenance of every correlation edge |

The conditions table regenerates with
`research/experiments/baselines/run_conditions.py --only agg`.

`*_failures.jsonl` files list the model calls that failed and were run again.

Two data notes:

- **Real-log stratum.** Incidents 002, 003, 011 and 012 were found to carry
  answer-conditioned synthetic logs (E = 0.46-1.00) rather than published
  telemetry. They were replaced with four documented incidents whose
  postmortems publish verbatim logs, so the stratum stays at 50. Six ground
  truths that had been truncated at markdown links were repaired from their
  source postmortems, and every judge re-scored them. The three raters had read
  the older texts of 002, 012, 072 and 089, so the judges' scores of the rated
  texts are taken against the cause in the raters' sheets.
- **Known flaws of the records.** Listed in
  `research/data/real_incidents/corpus_notes.json`.
