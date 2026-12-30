#!/usr/bin/env python3
"""
Statistical analysis of the committed benchmark results.

Every reported number must be derivable by running this script, offline, on
the files committed under research/results/ — no ad-hoc notebook math.
Produces:

  - per-judge pipeline scores with bootstrap 95% confidence intervals
  - inter-judge agreement (pairwise Spearman on per-incident scores)
  - stratification: real vs synthetic logs, category, evidence explicitness
  - zero-shot vs pipeline vs pipeline+RAG: paired Wilcoxon tests per judge
    and pooled per incident, how often RAG lowered / raised a score, the
    spread of per-incident effects and what an oracle gate would gain
  - markdown report + machine-readable JSON (results/accuracy/analysis_report.{md,json})

Inputs (all committed):
  results/accuracy/condition_c2.json              pipeline scores per judge, E, real/synthetic
  results/baselines/judged_{claude,llama,qwen}.jsonl  zero-shot and RAG scores per judge
  results/baselines/generations.jsonl             which predictions exist
  results/baselines/conditions.json               cross-check for the pooled deltas

Usage:
  uv run --with scipy python research/tools/analyze_results.py
"""

import json
import os
import random
import statistics
import sys
from pathlib import Path

try:
    from scipy.stats import wilcoxon, spearmanr, mannwhitneyu
except ImportError:
    raise SystemExit("scipy required: uv run --with scipy python research/tools/analyze_results.py")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RESULTS = Path(os.environ.get("RESULTS_DIR", PROJECT_ROOT / "results"))   # RESULTS_DIR moves the results folder
C2_FILE = RESULTS / "accuracy" / "condition_c2.json"
CONDITIONS = RESULTS / "baselines"
INCIDENT_DIR = PROJECT_ROOT / "data" / "real_incidents"
OUT_DIR = RESULTS / "accuracy"
JUDGES = ["claude", "llama", "qwen"]
BOOTSTRAP_N = 10_000
SEED = 42


def require(path: Path) -> Path:
    if not path.exists():
        raise SystemExit(f"missing input: {path}")
    return path


def read_jsonl(path: Path) -> dict:
    """One row per id; a resumed run can append a duplicate, last wins."""
    rows = {}
    for raw in require(path).read_text().splitlines():
        if raw.strip():
            rec = json.loads(raw)
            rows[rec["id"]] = rec
    return rows


def bootstrap_ci(values: list, stat=statistics.mean, n: int = BOOTSTRAP_N) -> tuple:
    """Percentile bootstrap 95% CI."""
    if not values:
        return (0.0, 0.0)
    rng = random.Random(SEED)
    stats_ = sorted(
        stat([rng.choice(values) for _ in values]) for _ in range(n)
    )
    return (round(stats_[int(0.025 * n)], 4), round(stats_[int(0.975 * n)], 4))


def load_pipeline() -> list:
    """condition_c2.json per-incident rows: id, E, claude, llama, qwen, logs_available."""
    return json.loads(require(C2_FILE).read_text())["per_incident"]


def load_categories() -> dict:
    cats = {}
    for d in sorted(INCIDENT_DIR.glob("incident_*")):
        gt = d / "ground_truth.json"
        if gt.exists():
            cats[d.name] = json.loads(gt.read_text()).get("category", "Unknown")
    return cats


def analyze_pipeline(report: dict, lines: list, rows: list) -> None:
    cats = load_categories()
    tiers = [("E<0.10", 0.0, 0.10), ("0.10<=E<0.20", 0.10, 0.20),
             ("0.20<=E<0.35", 0.20, 0.35), ("E>=0.35", 0.35, 1.01)]
    lines.append(f"## Pipeline RCA accuracy ({len(rows)} incidents)\n")
    for judge in JUDGES:
        scored = [r for r in rows if r.get(judge) is not None]
        scores = [r[judge] for r in scored]
        acc7 = [1 if s >= 0.7 else 0 for s in scores]
        entry = {
            "n_scored": len(scores),
            "mean": round(statistics.mean(scores), 4),
            "mean_ci95": bootstrap_ci(scores),
            "acc@0.7": round(sum(acc7) / len(acc7), 4),
            "acc@0.7_ci95": bootstrap_ci(acc7),
            "acc@0.5": round(sum(1 for s in scores if s >= 0.5) / len(scores), 4),
        }
        real = [r[judge] for r in scored if r["logs_available"]]
        synth = [r[judge] for r in scored if not r["logs_available"]]
        entry["strata"] = {
            "real_logs": {"n": len(real), "mean": round(statistics.mean(real), 4)},
            "synthetic_logs": {"n": len(synth), "mean": round(statistics.mean(synth), 4)},
            "real_vs_synth_mannwhitney_p": float(mannwhitneyu(real, synth, alternative="two-sided")[1]),
        }
        by_cat: dict = {}
        for r in scored:
            by_cat.setdefault(cats.get(r["id"], "Unknown"), []).append(r[judge])
        entry["by_category"] = {c: {"n": len(v), "mean": round(statistics.mean(v), 4)} for c, v in sorted(by_cat.items())}
        # Conditional-on-E reporting: aggregate numbers can't hide leakage.
        entry["by_E_tier"] = {}
        for name, lo, hi in tiers:
            vals = [r[judge] for r in scored if lo <= r["E"] < hi]
            entry["by_E_tier"][name] = {"n": len(vals), "mean": round(statistics.mean(vals), 4) if vals else None}

        report["pipeline"][judge] = entry
        s = entry["strata"]
        lines.append(
            f"- **{judge}** (n={entry['n_scored']}): mean {entry['mean']} (CI95 {entry['mean_ci95']}), "
            f"acc@0.7 {entry['acc@0.7']:.1%} (CI95 {entry['acc@0.7_ci95']}) | real logs {s['real_logs']['mean']} "
            f"(n={s['real_logs']['n']}) vs synthetic {s['synthetic_logs']['mean']} (n={s['synthetic_logs']['n']}), "
            f"Mann-Whitney p={s['real_vs_synth_mannwhitney_p']:.2g}\n"
        )
        tier_str = " | ".join(f"{k}: {v['mean']} (n={v['n']})" for k, v in entry["by_E_tier"].items())
        lines.append(f"  - by E tier: {tier_str}\n")

    lines.append("\n### Inter-judge agreement (Spearman, per-incident pipeline scores)\n")
    report["pipeline"]["inter_judge"] = {}
    for i, a in enumerate(JUDGES):
        for b in JUDGES[i + 1:]:
            shared = [r for r in rows if r.get(a) is not None and r.get(b) is not None]
            rho, p = spearmanr([r[a] for r in shared], [r[b] for r in shared])
            report["pipeline"]["inter_judge"][f"{a}-{b}"] = {"rho": round(float(rho), 3), "p": float(p), "n": len(shared)}
            lines.append(f"- {a} vs {b}: rho={rho:.3f} (p={p:.2g}, n={len(shared)})\n")


def paired_deltas(rows: list) -> dict:
    """judge -> {"rag": [(id, rag - pipeline)], "zero": [(id, zero-shot - pipeline)]}
    over every incident-judge pair where both scores exist.  Rounded to six decimals, here and in
    the pooled means: 0.3 - 0.1 and 0.4 - 0.2 must tie in the Wilcoxon test."""
    pipe = {r["id"]: r for r in rows}
    gens = read_jsonl(CONDITIONS / "generations.jsonl")
    out = {}
    for judge in JUDGES:
        out[judge] = {"rag": [], "zero": []}
        for iid, rec in read_jsonl(CONDITIONS / f"judged_{judge}.jsonl").items():
            p = pipe.get(iid, {}).get(judge)
            if p is None:
                continue
            g = gens.get(iid, {})
            # A prediction that was never generated is unscored, not wrong:
            # some judged rows carry 0.0 for it (same gate as run_conditions.py).
            if rec.get("rag") is not None and (g.get("rag_pred") or "").strip():
                out[judge]["rag"].append((iid, round(rec["rag"] - p, 6)))
            z = rec.get("zero_" + judge)
            if z is not None and (g.get("zero_" + judge) or "").strip():
                out[judge]["zero"].append((iid, round(z - p, 6)))
    return out


def analyze_conditions(report: dict, lines: list, rows: list) -> None:
    lines.append("\n## Zero-shot vs pipeline vs pipeline+RAG (all 250 incidents)\n")
    rag_by_incident: dict = {}     # id -> [rag - pipeline, per judge]
    zero_by_incident: dict = {}    # id -> [zero-shot - pipeline, per judge]
    lowered = raised = pairs = 0
    for judge, deltas in paired_deltas(rows).items():
        rag_d = [d for _, d in deltas["rag"]]
        zero_d = [d for _, d in deltas["zero"]]
        for iid, d in deltas["rag"]:
            rag_by_incident.setdefault(iid, []).append(d)
        for iid, d in deltas["zero"]:
            zero_by_incident.setdefault(iid, []).append(d)
        pairs += len(rag_d)
        lowered += sum(d < 0 for d in rag_d)
        raised += sum(d > 0 for d in rag_d)
        entry = {
            "rag_minus_pipeline": {"n": len(rag_d), "mean": round(statistics.mean(rag_d), 4),
                                   "ci95": bootstrap_ci(rag_d), "wilcoxon_p": float(wilcoxon(rag_d)[1]),
                                   # Use RAG only where it helps: the best any per-incident gate could do.
                                   "oracle_gate_gain": round(statistics.mean(max(0.0, d) for d in rag_d), 4)},
            "zero_minus_pipeline": {"n": len(zero_d), "mean": round(statistics.mean(zero_d), 4),
                                    "ci95": bootstrap_ci(zero_d), "wilcoxon_p": float(wilcoxon(zero_d)[1])},
        }
        report["conditions"][judge] = entry
        r, z = entry["rag_minus_pipeline"], entry["zero_minus_pipeline"]
        lines.append(f"- **{judge}**: RAG-pipeline {r['mean']:+.4f} (n={r['n']}, p={r['wilcoxon_p']:.2g}, "
                     f"oracle gate {r['oracle_gate_gain']:+.4f}) | "
                     f"zero-shot-pipeline {z['mean']:+.4f} (n={z['n']}, p={z['wilcoxon_p']:.2g})\n")

    # Primary pooled tests: one delta per incident (mean across judges), so
    # the Wilcoxon sees independent units instead of correlated judgments.
    rag_inc = [round(statistics.mean(v), 6) for v in rag_by_incident.values()]
    zero_inc = [round(statistics.mean(v), 6) for v in zero_by_incident.values()]
    pooled = {
        "rag_minus_pipeline": {"n_incidents": len(rag_inc), "mean": round(statistics.mean(rag_inc), 4),
                               "ci95": bootstrap_ci(rag_inc), "wilcoxon_p": float(wilcoxon(rag_inc)[1]),
                               "incident_judge_pairs": pairs, "pairs_lowered": int(lowered),
                               "pairs_raised": int(raised),
                               "per_incident_range": [round(min(rag_inc), 2), round(max(rag_inc), 2)],
                               # Use RAG only where it helps: the best any per-incident gate could do.
                               "oracle_gate_gain": round(statistics.mean(max(0.0, d) for d in rag_inc), 4)},
        "zero_minus_pipeline": {"n_incidents": len(zero_inc), "mean": round(statistics.mean(zero_inc), 4),
                                "ci95": bootstrap_ci(zero_inc), "wilcoxon_p": float(wilcoxon(zero_inc)[1])},
    }
    report["conditions"]["pooled_per_incident"] = pooled
    r, z = pooled["rag_minus_pipeline"], pooled["zero_minus_pipeline"]
    lines.append(f"\n**Pooled per incident**: RAG-pipeline {r['mean']:+.4f} (n={r['n_incidents']}, "
                 f"p={r['wilcoxon_p']:.2g}); lowered {r['pairs_lowered']} / raised {r['pairs_raised']} of "
                 f"{r['incident_judge_pairs']} incident-judge pairs; per-incident range {r['per_incident_range']}; "
                 f"oracle gate {r['oracle_gate_gain']:+.4f}\n")
    lines.append(f"**Pooled per incident**: zero-shot-pipeline {z['mean']:+.4f} (n={z['n_incidents']}, "
                 f"p={z['wilcoxon_p']:.2g})\n")

    # The same deltas are computed by run_conditions.py; disagreeing with it
    # means one of the two reads the data wrongly.
    stored = json.loads(require(CONDITIONS / "conditions.json").read_text())["deltas"]
    for ours, theirs in ((r, stored["pooled_rag_minus_pipe"]), (z, stored["pooled_zero_minus_pipe"])):
        if ours["n_incidents"] != theirs["n"] or abs(ours["mean"] - theirs["mean_delta"]) > 1e-3:
            raise SystemExit(f"pooled delta {ours['mean']} (n={ours['n_incidents']}) disagrees with conditions.json "
                             f"{theirs['mean_delta']} (n={theirs['n']})")


def main():
    report = {"pipeline": {}, "conditions": {}}
    lines = ["# LogChain results analysis\n",
             f"(generated by analyze_results.py from research/results/; bootstrap n={BOOTSTRAP_N}, seed={SEED})\n"]
    rows = load_pipeline()
    analyze_pipeline(report, lines, rows)
    analyze_conditions(report, lines, rows)

    OUT_DIR.mkdir(exist_ok=True)
    out_json = OUT_DIR / "analysis_report.json"
    out_md = OUT_DIR / "analysis_report.md"
    out_json.write_text(json.dumps(report, indent=2))
    out_md.write_text("".join(lines))
    print("".join(lines))
    print(f"\nWritten: {out_md} and {out_json}")


if __name__ == "__main__":
    sys.exit(main())
