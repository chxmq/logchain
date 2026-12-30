#!/usr/bin/env python3
"""
Accuracy conditional on evidence explicitness E, by stratum, for all 250 incidents.

E is the share of the root cause's content words found in the incident's logs
(check_log_leakage.leakage_ratio on logs.txt: the gated log of a synthetic
incident, the published log of a real one).  Per judge this reports

  - the four E tiers (E < 0.10, 0.10-0.20, 0.20-0.35, E >= 0.35): incidents
    (real and synthetic) and the mean narrative score, overall and per stratum
  - Spearman correlation of E with the score, within the synthetic stratum,
    within the real-log stratum, and pooled
  - real versus synthetic at the lowest tier (Mann-Whitney), and the raw and
    E-adjusted real-minus-synthetic gap (least squares on E, bootstrap 95% CI)

Inputs:  results/accuracy/judged_{claude,llama,qwen}.jsonl   (column "narrative")
         data/real_incidents/*/ground_truth.json, logs.txt
Output:  results/accuracy/e_strata.json   (RESULTS_DIR moves the results folder)

Usage:   python e_strata.py
"""

import json
import os
import random
import statistics
import sys
from pathlib import Path

import numpy as np
from scipy.stats import mannwhitneyu, spearmanr

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check_log_leakage import leakage_ratio  # noqa: E402

RESEARCH = HERE.parent
INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
JUDGES = ("claude", "llama", "qwen")
TIERS = (("E<0.10", 0.0, 0.10), ("0.10<=E<0.20", 0.10, 0.20), ("0.20<=E<0.35", 0.20, 0.35), ("E>=0.35", 0.35, 1.01))
BOOT, SEED = 10_000, 42


def incidents() -> dict:
    out = {}
    for d in sorted(INCIDENT_DIR.glob("incident_*")):
        gt = json.loads((d / "ground_truth.json").read_text())
        out[d.name] = {"E": leakage_ratio(gt.get("root_cause", ""), (d / "logs.txt").read_text()),
                       "real": bool(gt.get("logs_available"))}
    return out


def scores(judge: str) -> dict:
    path = RESULTS / "accuracy" / f"judged_{judge}.jsonl"
    rows = {}
    for line in path.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            rows[r["id"]] = r.get("narrative")
    return rows


def mean(v):
    return round(statistics.mean(v), 6) if v else None


def gap_adjusted(rows: list) -> dict:
    """Real minus synthetic: raw, and after a least-squares adjustment for E; bootstrap 95% CI."""
    def fit(rs):
        y = np.array([r["score"] for r in rs])
        x = np.array([[1.0, r["E"], float(r["real"])] for r in rs])
        beta = np.linalg.lstsq(x, y, rcond=None)[0]
        raw = y[x[:, 2] == 1].mean() - y[x[:, 2] == 0].mean()
        return raw, beta[2]
    raw, adj = fit(rows)
    rng = random.Random(SEED)
    draws = []
    for _ in range(BOOT):
        s = [rng.choice(rows) for _ in rows]
        if 0 < sum(r["real"] for r in s) < len(s):
            draws.append(fit(s)[1])
    draws.sort()
    return {"raw": round(float(raw), 6), "adjusted": round(float(adj), 6),
            "adjusted_ci95": [round(draws[int(0.025 * len(draws))], 6), round(draws[int(0.975 * len(draws))], 6)]}


def main():
    inc = incidents()
    report = {"n_incidents": len(inc), "tiers": [t[0] for t in TIERS],
              "composition": {}, "by_judge": {}}
    for name, lo, hi in TIERS:
        ids = [i for i, r in inc.items() if lo <= r["E"] < hi]
        report["composition"][name] = {"n": len(ids), "real": sum(inc[i]["real"] for i in ids),
                                       "synthetic": sum(not inc[i]["real"] for i in ids)}
    for judge in JUDGES:
        sc = scores(judge)
        rows = [{"id": i, "E": inc[i]["E"], "real": inc[i]["real"], "score": sc[i]}
                for i in sorted(inc) if sc.get(i) is not None]
        entry = {"n_scored": len(rows), "tiers": {}}
        for name, lo, hi in TIERS:
            sel = [r for r in rows if lo <= r["E"] < hi]
            entry["tiers"][name] = {"n": len(sel), "mean": mean([r["score"] for r in sel]),
                                    "real": {"n": sum(r["real"] for r in sel),
                                             "mean": mean([r["score"] for r in sel if r["real"]])},
                                    "synthetic": {"n": sum(not r["real"] for r in sel),
                                                  "mean": mean([r["score"] for r in sel if not r["real"]])}}
        for label, sel in (("pooled", rows), ("synthetic", [r for r in rows if not r["real"]]),
                           ("real", [r for r in rows if r["real"]])):
            rho, p = spearmanr([r["E"] for r in sel], [r["score"] for r in sel])
            entry[f"spearman_{label}"] = {"n": len(sel), "rho": round(float(rho), 3), "p": float(f"{p:.3g}")}
        low = [r for r in rows if r["E"] < 0.10]
        a = [r["score"] for r in low if r["real"]]
        b = [r["score"] for r in low if not r["real"]]
        entry["lowest_tier_real_vs_synthetic"] = {
            "n_real": len(a), "n_synthetic": len(b), "mean_real": mean(a), "mean_synthetic": mean(b),
            "mannwhitney_p": float(f"{mannwhitneyu(a, b, alternative='two-sided')[1]:.3g}")}
        entry["real_minus_synthetic"] = gap_adjusted(rows)
        entry["real_minus_synthetic"]["mannwhitney_p"] = float(f"{mannwhitneyu([r['score'] for r in rows if r['real']], [r['score'] for r in rows if not r['real']], alternative='two-sided')[1]:.3g}")
        entry["real_mean"] = mean([r["score"] for r in rows if r["real"]])
        entry["synthetic_mean"] = mean([r["score"] for r in rows if not r["real"]])
        report["by_judge"][judge] = entry
    out = RESULTS / "accuracy" / "e_strata.json"
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print(f"\nWritten: {out}")


if __name__ == "__main__":
    main()
