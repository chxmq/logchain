# Outside datasets

The evidence audit (`tools/check_log_leakage.py`: evidence explicitness E, the gate at 0.35, the banned-phrase check) applied to two public datasets whose logs a language model wrote from a known answer, set beside the leaky, gated and real logs of this benchmark.

| Dataset | Licence | Revision used | Items | Generator saw |
|---|---|---|---|---|
| SLS-Bench, `dynatrace-oss/SLS-Bench` | CC BY 4.0 | `5faa2560af5522ea25502e9d86d7470c92c4c355` | 90 log streams, 5,038,418 rows | the public post-mortem, root cause included |
| CloudAnoBench, `jayzou3773/CloudAnoBench` | CC BY 4.0 | `2bcf820c10ed135c989c98ca50800eed966a76f4` | 1,252 cases, 1,234 audited | the scenario, which is the label |

Attribution: SLS-Bench, V. Iakovlev, M. Spanring, M. Flechl (Dynatrace Research), arXiv:2610.16412; CloudAnoBench, X. Zou et al., arXiv:2508.01844. The datasets are not copied into this repository, except for the names and descriptions of 44 CloudAnoBench scenarios in `outside_datasets.json`.

## Download

Each into its own new, empty folder, outside the repository (the downloads are untrusted data: only read as text, never executed).

```bash
D=/path/to/outside-data            # any folder outside the repository
mkdir -p $D/sls-bench && cd $D/sls-bench
R=https://huggingface.co/datasets/dynatrace-oss/SLS-Bench/resolve/5faa2560af5522ea25502e9d86d7470c92c4c355
for f in README.md problems.jsonl logs.zip; do curl -sL -o $f $R/$f; done      # logs.zip 119 MB, 826 MB unpacked; it is read in place, not extracted

mkdir -p $D/cloudanobench && cd $D/cloudanobench
R=https://huggingface.co/datasets/jayzou3773/CloudAnoBench/resolve/2bcf820c10ed135c989c98ca50800eed966a76f4
curl -sL -o README.md $R/README.md
# the 1,252 files <anom|mali|norm>_dataset/scenario_N/<kind>_N_M.log (17 MB); the list is
#   curl -s https://huggingface.co/api/datasets/jayzou3773/CloudAnoBench/revision/2bcf820c10ed135c989c98ca50800eed966a76f4
# (field siblings[].rfilename); fetch each .log below the same relative path with curl "$R/<path>"
```

The metrics `.csv` files are not needed: E is a text measure.

## Run

```bash
python research/experiments/outside_datasets/run_experiment.py --sls $D/sls-bench --cloud $D/cloudanobench
```

About one minute. Writes `research/results/outside_datasets/`:

- `outside_datasets.json`: per group n, mean, median, maximum E, the number and share at or above the gate, the number with E = 0, the items with a banned phrase, and the shuffled-pairing baseline; per-scenario table for CloudAnoBench; per-phrase counts for SLS-Bench.
- `per_item_E.csv`: one row per item (`dataset, group, item, E, E_shuffled_mean, E_warn_and_above, n_cause_words, banned_phrases`), with this benchmark's items included.
- `ecdf.csv`: the empirical distribution function of E on a 0.01 grid, one column per group, observed and shuffled; the data of the comparison figure.

## Definitions (fixed before the run)

- **E** is `check_log_leakage.leakage_ratio(cause, logs)`, unchanged: the share of the cause's content words (lower-cased letter runs of four or more, stop list removed) that occur in the logs. The gate is E at or above 0.35. For speed the logs of an SLS-Bench stream are reduced to their word set first (`leakage_ratio` extracts the same words from the reduced text; the script asserts equality on the first item).
- **SLS-Bench cause**: the text under `### Summary` inside `## Primary diagnosis` of the reference answer in `problems.jsonl` (present in all 90). The incident models are in the authors' code repository (`data/complete/incident-models`), not in the dataset repository read here. The summary is written to describe only what the logs show, so part of its overlap with the logs is by design; the remainder of the answer is not used because its evidence section quotes log templates, which would raise the overlap further. **Log text**: the `message` column of every row of `logs/<id>.csv`. Second column: only rows at WARN, WARNING, ERROR, CRITICAL or FATAL.
- **CloudAnoBench cause**: the scenario's name and one-line description from the dataset README (`Scenario N: <name> - <description>`), shared by every case of the scenario. Scenario 17 of the anomaly set has the description "(Additional anomaly scenario)" and its 18 cases are left out. **Log text**: the whole `.log` file. Cases are reported by set: anomaly, malicious, normal (the normal scenarios are benign operations the logs are meant to explain).
- **Banned phrases**: `banned_phrase_hits`, on the full log text.
- **This benchmark**: leaky and gated logs of the 200 paired incidents and the 50 real-log incidents, built exactly as `tools/make_paper_numbers.py` builds them.
- **Shuffled pairing**: the logs of each item scored against the cause of another item (a derangement; for CloudAnoBench, a case of another scenario), 1,000 shuffles, seed 42. It shows what E is when the cause is not the item's own. The reported interval is the 2.5 to 97.5 percentile of the 1,000 per-shuffle means; the p-value is the share of shuffles (with the observed one counted) whose mean E is at least the observed mean.

## Reading the result

E measures whether the cause's words are in the logs, not whether a line gives the answer away. A high E is expected where the benchmark was built so that the cause can be worked out from the logs; the comparison that carries the argument is the excess over the shuffled baseline and the position next to real telemetry. Both datasets have a single version of each log, so there is no clean arm and inflation cannot be measured. SLS-Bench streams have tens of thousands of rows, ours tens of lines, so a raw E is larger for a longer log; the shuffled baseline is computed on the same logs.
