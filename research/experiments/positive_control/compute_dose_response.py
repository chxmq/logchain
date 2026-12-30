#!/usr/bin/env python3
"""
Dose-response analysis: evidence explicitness E(i) vs per-incident judge score on the leaky logs.

E(i) is the leakage ratio from research/tools/check_log_leakage.py:
the fraction of the ground-truth root cause's content words (lower-cased
words of 4+ letters, minus a generic stopword list) that appear verbatim
in the incident's leaky logs (logs_leaky.txt).

The scores are each judge's score of the pipeline narrative (llama3.2:3b) on the
leaky logs, from the one-session files multi_judge/judged_<judge>.jsonl
(field "leaky"; tools/judge_tables.py), over the 200 synthetic incidents.  The
top-level result is the Claude judge's; the other judges are under by_judge.
RESULTS_DIR moves the results folder.

Output: research/results/positive_control/dose_response.json with per-incident
{incident_id, E, leaky_score}, Spearman rho / p / n, and generation metadata.

Usage:
  python research/experiments/positive_control/compute_dose_response.py
"""

import json
import os
import sys
from pathlib import Path

from scipy.stats import spearmanr

REPO_ROOT = Path(__file__).resolve().parents[3]
TOOLS_DIR = REPO_ROOT / "research" / "tools"
INCIDENT_DIR = REPO_ROOT / "research" / "data" / "real_incidents"
RESULTS = Path(os.environ.get("RESULTS_DIR", REPO_ROOT / "research" / "results")) / "positive_control"
SESSIONS = RESULTS / "multi_judge"
HEADLINE_JUDGE = "claude"
OUT = RESULTS / "dose_response.json"

sys.path.insert(0, str(TOOLS_DIR))
from check_log_leakage import leakage_ratio  # noqa: E402


def dose_response(judge: str) -> dict:
    """E(i) against the judge's score of the leaky narrative, one row per incident."""
    last = {rec["id"]: rec.get("leaky") for rec in map(json.loads, (SESSIONS / f"judged_{judge}.jsonl").read_text().splitlines())}
    rows = []
    for iid, leaky_score in sorted(last.items()):
        folder = INCIDENT_DIR / iid
        logs_file = folder / "logs_leaky.txt"
        if leaky_score is None or not logs_file.exists():
            print(f"skipping {iid}: leaky_score={leaky_score}, logs_leaky.txt exists={logs_file.exists()}")
            continue
        gt = json.loads((folder / "ground_truth.json").read_text())
        rows.append({"incident_id": iid, "E": round(leakage_ratio(gt.get("root_cause", ""), logs_file.read_text()), 6),
                     "leaky_score": leaky_score})
    rho, p = spearmanr([r["E"] for r in rows], [r["leaky_score"] for r in rows])
    return {"spearman_rho": round(float(rho), 6), "p_value": float(p), "n": len(rows), "incidents": rows}


def main():
    by_judge = {f.stem.replace("judged_", ""): dose_response(f.stem.replace("judged_", ""))
                for f in sorted(SESSIONS.glob("judged_*.jsonl"))}
    result = {
        "metadata": {
            "description": (
                "Dose-response between evidence explicitness E(i) and per-incident "
                "judge score on the leaky logs. E(i) = leakage_ratio(root_cause, logs_leaky.txt) "
                "from research/tools/check_log_leakage.py: fraction of root-cause "
                "content words (lower-cased [a-z]{4,} minus stopwords) present in "
                "the leaky logs. Scores: the pipeline narrative (llama3.2:3b) on the leaky logs."
            ),
            "e_source": "research/data/real_incidents/<id>/logs_leaky.txt vs ground_truth.json root_cause",
            "score_source": "research/results/positive_control/multi_judge/judged_<judge>.jsonl (leaky)",
            "headline_judge": HEADLINE_JUDGE,
            "statistic": "Spearman rank correlation (scipy.stats.spearmanr)",
            "generated_by": "research/experiments/positive_control/compute_dose_response.py",
        },
        **by_judge[HEADLINE_JUDGE],
        "by_judge": {j: {k: v for k, v in r.items() if k != "incidents"} for j, r in by_judge.items()},
    }
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    for j, r in by_judge.items():
        print(f"{j}: n={r['n']}  spearman rho={r['spearman_rho']:.4f}  p={r['p_value']:.3g}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
