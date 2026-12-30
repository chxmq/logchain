#!/usr/bin/env python3
"""
Do the most-represented organizations drive the headline scores?

Compares pipeline narrative scores for incidents from the five most frequent
organizations against the long tail, per judge.  Wikimedia and GitLab supply
two-thirds of the real-log stratum, which scores higher because its telemetry
is more explicit, so the comparison is made within each stratum (pooled
numbers are reported too, to show the confound).

Usage:  python research/tools/provider_tier.py -> results/accuracy/provider_tier.json
"""

import json
import os
from collections import Counter
from pathlib import Path

from scipy.stats import mannwhitneyu

RESEARCH = Path(__file__).resolve().parents[1]
INCIDENTS = RESEARCH / "data" / "real_incidents"
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))   # RESULTS_DIR moves the results folder
JUDGED = RESULTS / "accuracy" / "judgments.jsonl"


def main():
    scores = {r["id"]: r for r in (json.loads(l) for l in JUDGED.read_text().splitlines() if l.strip())}
    org = {d.name: json.loads((d / "metadata.json").read_text())["company"].lower()
           for d in INCIDENTS.glob("incident_*")}
    real = {d.name: bool(json.loads((d / "ground_truth.json").read_text()).get("logs_available"))
            for d in INCIDENTS.glob("incident_*")}
    top5 = [o for o, _ in Counter(org.values()).most_common(5)]
    report = {"top5": top5, "tests": {}}
    for label, keep in (("synthetic", lambda i: not real[i]), ("real", lambda i: real[i]),
                        ("pooled", lambda i: True)):
        for judge in ("claude", "llama", "qwen"):
            ids = [i for i in scores if keep(i) and scores[i].get(judge) is not None]
            a = [scores[i][judge] for i in ids if org[i] in top5]
            b = [scores[i][judge] for i in ids if org[i] not in top5]
            report["tests"][f"{label}/{judge}"] = {
                "n_top5": len(a), "n_tail": len(b),
                "mean_top5": round(sum(a) / len(a), 4), "mean_tail": round(sum(b) / len(b), 4),
                "mannwhitney_p": float(f"{mannwhitneyu(a, b).pvalue:.3g}")}
    out = RESULTS / "accuracy" / "provider_tier.json"
    out.write_text(json.dumps(report, indent=2))
    for k, v in report["tests"].items():
        print(f"{k:<16} top5 {v['mean_top5']:.3f} (n={v['n_top5']}) vs tail {v['mean_tail']:.3f} "
              f"(n={v['n_tail']})  p={v['mannwhitney_p']}")


if __name__ == "__main__":
    main()
