#!/usr/bin/env python3
"""
Generate the human-evaluation sheets from the baselines experiment (baselines).

For each holdout incident, the three system outputs (zero-shot, pipeline
baseline, RAG) are shuffled into slots A/B/C, so the slot does not tell a rater
which condition wrote a prediction.  The text still can: a prediction with
retrieval mentions a past incident.  The slot->condition mapping is written to a
separate answer key that raters must NOT see.

Outputs (this folder):
  rating_sheet.csv   — one row per incident: ground truth + predictions A/B/C
                       and empty rating columns.  Give an identical copy to
                       each rater; they fill rating_A/B/C with 0, 1, or 2.
  answer_key.json    — slot->condition mapping per incident.  KEEP HIDDEN.
  INSTRUCTIONS.md    — rating rubric for the raters.

Rubric: 2 = correct root cause, 1 = partially correct / right direction,
0 = wrong or unrelated.

The released answer_key.json is the one the ratings were made with.  rating_sheet.csv (also in
human_eval_package.zip) differs from the raters' copies in two rows: the documented cause of
incident_072 and incident_089 was cut off there and is corrected here.  The filled sheets
(rating_sheet_rater_<letter>.csv) show what the raters read.  Running this overwrites
rating_sheet.csv and answer_key.json, so run it only to make a new set of sheets.

Usage (after baselines/run_experiment.py has produced rag_comparison_<judge>.json):
  python research/experiments/human_evaluation/make_human_eval_sheets.py
"""

import csv
import json
import random
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASELINES_DIR = PROJECT_ROOT / "experiments" / "baselines" / "data"
INCIDENT_DIR = PROJECT_ROOT / "data" / "real_incidents"
OUT_DIR = Path(__file__).parent
SEED = 1337  # different from the experiment seed on purpose
CONDITIONS = ["zero_shot_pred", "baseline_pred", "rag_pred"]

INSTRUCTIONS = """# Human evaluation instructions

You are rating root-cause predictions for real production incidents.

For each row in rating_sheet.csv you see the incident's documented ground
truth and three anonymous predictions (A, B, C). For EACH prediction enter:

  2 — correct: identifies the actual root cause
  1 — partially correct: right direction/component but incomplete or vague
  0 — wrong: incorrect or unrelated to the actual cause

Rules:
- Rate each prediction independently; ties are fine.
- Do not discuss ratings with other raters until everyone has finished.
- Do not try to guess which system produced which prediction.
- Save your filled sheet as rating_sheet_rater_<letter>.csv, with the letter you were given.
"""


def main():
    # Use any judge's results file — predictions are judge-independent for
    # baseline/rag; zero-shot differs per judge, so the first file found is used.
    source = None
    for judge in ["claude", "llama", "qwen"]:
        f = BASELINES_DIR / f"rag_comparison_{judge}.json"
        if f.exists():
            source = f
            break
    if source is None:
        raise SystemExit(f"No rag_comparison_<judge>.json in {BASELINES_DIR}: run baselines/run_experiment.py first.")

    data = json.loads(source.read_text())
    tests = [t for t in data["tests"] if all(t.get(c) for c in CONDITIONS)]
    if not tests:
        raise SystemExit(f"{source.name} holds no test with all three predictions")

    rng = random.Random(SEED)
    OUT_DIR.mkdir(exist_ok=True)
    key = {"source_file": source.name, "seed": SEED, "incidents": {}}

    with open(OUT_DIR / "rating_sheet.csv", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["incident_id", "ground_truth",
                         "prediction_A", "prediction_B", "prediction_C",
                         "rating_A", "rating_B", "rating_C"])
        for t in tests:
            gt_file = INCIDENT_DIR / t["id"] / "ground_truth.json"
            ground_truth = json.loads(gt_file.read_text())["root_cause"] if gt_file.exists() else ""
            conds = CONDITIONS.copy()
            rng.shuffle(conds)
            key["incidents"][t["id"]] = {slot: cond.replace("_pred", "")
                                         for slot, cond in zip("ABC", conds)}
            writer.writerow([t["id"], ground_truth,
                             t[conds[0]], t[conds[1]], t[conds[2]], "", "", ""])

    (OUT_DIR / "answer_key.json").write_text(json.dumps(key, indent=2))
    (OUT_DIR / "INSTRUCTIONS.md").write_text(INSTRUCTIONS)
    print(f"Wrote {len(tests)} incidents to {OUT_DIR}/rating_sheet.csv")
    print("Answer key (do not share with raters):", OUT_DIR / "answer_key.json")


if __name__ == "__main__":
    main()
