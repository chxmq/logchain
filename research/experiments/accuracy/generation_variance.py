#!/usr/bin/env python3
"""
How much does a second run of the pipeline move the scores?

Two runs on the same gated logs can give different texts, even at temperature 0 with
a fixed seed.  tools/write_narratives.py --set repeat runs the 200 synthetic
incidents a second time; tools/judge_tables.py --table repeat has the Claude judge
score both narratives of an incident in one session.  The two released runs also
differ in machine (a laptop, then a GPU server) and in the parser's token cap (added
near the end of the first run, on for all of the second), so the change below covers
both.  This reports, over the 200 incidents:

  mean_difference       mean of (second run - first run) with an incident bootstrap 95% interval
  mean_abs_difference   mean per-incident absolute change, with an interval
  identical_texts       incidents whose two narratives are the same text (their score
                        change is the judge's own noise)
  mean_abs_difference_identical / _different   the change split by that
  spearman              rank correlation of the two runs' per-incident scores

The intervals of the other experiments treat the narratives as fixed; this is the
size of the variation they leave out.

Usage: python generation_variance.py -> results/accuracy/generation_variance.json
       (RESULTS_DIR moves the results folder)
"""

import json
import os
import random
import statistics
from pathlib import Path

from scipy.stats import spearmanr

RESEARCH = Path(__file__).resolve().parents[2]
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results")) / "accuracy"
SEED = 42
BOOT_N = 10_000


def read_jsonl(path: Path) -> dict:
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def interval(values: list, stat=statistics.mean) -> list:
    rng = random.Random(SEED)
    boot = sorted(stat(rng.choices(values, k=len(values))) for _ in range(BOOT_N))
    return [round(boot[int(0.025 * BOOT_N)], 4), round(boot[int(0.975 * BOOT_N) - 1], 4)]


def main():
    first = read_jsonl(RESULTS / "predictions.jsonl")
    second = read_jsonl(RESULTS / "predictions_repeat.jsonl")
    scores = read_jsonl(RESULTS / "repeat_judged_claude.jsonl")
    ids = sorted(i for i in scores if scores[i].get("gated") is not None and scores[i].get("repeat") is not None)
    diff = [scores[i]["repeat"] - scores[i]["gated"] for i in ids]
    same = [first[i]["narrative"] == second[i]["narrative"] for i in ids]
    a = [abs(d) for d in diff]
    rho = spearmanr([scores[i]["gated"] for i in ids], [scores[i]["repeat"] for i in ids])[0]
    report = {
        "judge": "claude", "n": len(ids), "boot_n": BOOT_N, "seed": SEED,
        "mean_first_run": round(statistics.mean(scores[i]["gated"] for i in ids), 4),
        "mean_second_run": round(statistics.mean(scores[i]["repeat"] for i in ids), 4),
        "mean_difference": round(statistics.mean(diff), 4), "mean_difference_ci95": interval(diff),
        "mean_abs_difference": round(statistics.mean(a), 4), "mean_abs_difference_ci95": interval(a),
        "identical_texts": sum(same),
        "mean_abs_difference_identical": round(statistics.mean(x for x, s in zip(a, same) if s), 4),
        "mean_abs_difference_different": round(statistics.mean(x for x, s in zip(a, same) if not s), 4),
        "spearman": round(float(rho), 3),
        "source": "results/accuracy/{predictions,predictions_repeat}.jsonl, repeat_judged_claude.jsonl"}
    (RESULTS / "generation_variance.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
