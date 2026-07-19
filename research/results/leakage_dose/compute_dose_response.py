#!/usr/bin/env python3
"""
Dose-response analysis: evidence explicitness E(i) vs per-incident v1 judge score.

E(i) is the leakage ratio from research/tools/check_log_leakage.py:
the fraction of the ground-truth root cause's content words (lower-cased
words of 4+ letters, minus a generic stopword list) that appear verbatim
in the incident's leaky v1 logs (logs_leaky.txt).

v1 judge scores come from the positive-control experiment checkpoint
(research/results/positive_control/checkpoint.jsonl; pipeline llama3.2:3b,
judge gpt-4o-mini, 197 paired synthetic incidents).

Output: research/results/leakage_dose/dose_response.json with per-incident
{incident_id, E, v1_score}, Spearman rho / p / n, and generation metadata.

Usage:
  .venv/bin/python research/results/leakage_dose/compute_dose_response.py
"""

import json
import sys
from datetime import date
from pathlib import Path

from scipy.stats import spearmanr

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = REPO_ROOT / "research" / "tools"
INCIDENT_DIR = REPO_ROOT / "research" / "data" / "real_incidents"
CHECKPOINT = REPO_ROOT / "research" / "results" / "positive_control" / "checkpoint.jsonl"
OUT = Path(__file__).resolve().parent / "dose_response.json"

sys.path.insert(0, str(TOOLS_DIR))
from check_log_leakage import leakage_ratio  # noqa: E402


def main():
    rows = []
    for line in CHECKPOINT.read_text().splitlines():
        rec = json.loads(line)
        iid = rec["id"]
        v1_score = rec.get("v1_score")
        folder = INCIDENT_DIR / iid
        logs_file = folder / "logs_leaky.txt"
        if v1_score is None or not logs_file.exists():
            print(f"skipping {iid}: v1_score={v1_score}, "
                  f"logs_leaky.txt exists={logs_file.exists()}")
            continue
        gt = json.loads((folder / "ground_truth.json").read_text())
        e = leakage_ratio(gt.get("root_cause", ""), logs_file.read_text())
        rows.append({"incident_id": iid, "E": round(e, 6), "v1_score": v1_score})

    rho, p = spearmanr([r["E"] for r in rows], [r["v1_score"] for r in rows])

    result = {
        "metadata": {
            "description": (
                "Dose-response between evidence explicitness E(i) and per-incident "
                "v1 judge score. E(i) = leakage_ratio(root_cause, logs_leaky.txt) "
                "from research/tools/check_log_leakage.py: fraction of root-cause "
                "content words (lower-cased [a-z]{4,} minus stopwords) present in "
                "the leaky v1 logs. v1 scores from the positive-control checkpoint "
                "(pipeline llama3.2:3b, judge gpt-4o-mini)."
            ),
            "e_source": "research/data/real_incidents/<id>/logs_leaky.txt vs ground_truth.json root_cause",
            "score_source": "research/results/positive_control/checkpoint.jsonl (v1_score)",
            "statistic": "Spearman rank correlation (scipy.stats.spearmanr)",
            "generated": "2026-07-11",
            "generated_by": "research/results/leakage_dose/compute_dose_response.py",
        },
        "spearman_rho": round(float(rho), 6),
        "p_value": float(p),
        "n": len(rows),
        "incidents": rows,
    }

    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(f"n={len(rows)}  spearman rho={rho:.4f}  p={p:.3g}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
