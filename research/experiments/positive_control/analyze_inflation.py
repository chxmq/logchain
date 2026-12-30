#!/usr/bin/env python3
"""
Inflation ratios (leaky / gated mean judge score) and differences (leaky - gated), each
with two bootstrap CIs.

The ratio of two means has small-sample bias and the percentile bootstrap
under-covers for it, so every ratio is reported with both the percentile
interval and the bias-corrected and accelerated (BCa) interval (Efron 1987),
from the same 10,000 paired resamples of incidents; the difference is reported
beside it with the same two intervals.  Neither interval propagates judge
stochasticity.

Every reader and every judge comes from the one-session files of
tools/judge_tables.py (multi_judge/judged_<judge>.jsonl: all arms and all
readers of an incident judged together), over the 200 paired synthetic
incidents:
  pipeline            the narrative of llama3.2:3b on the leaky and on the gated logs
  random / content / severity line   the line extractors of simple_readers
  Claude / Llama-3.3-70B zero-shot    larger_readers
The headline judge is Claude (claude-haiku-5-5); the other judges are listed in
readers_by_judge.

Usage:  python analyze_inflation.py   -> results/positive_control/inflation_summary.json
        (RESULTS_DIR moves the results folder)
"""

import json
import os
from pathlib import Path

import numpy as np
from scipy.stats import bootstrap

RESEARCH = Path(__file__).resolve().parents[2]
RESULTS_ROOT = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
RESULTS = RESULTS_ROOT / "positive_control"
HEADLINE_JUDGE = "claude"
# reader -> its leaky and gated score in a one-session row
SESSION_READERS = {"pipeline": ("leaky", "gated"), "random line": ("random_leaky", "random_gated"),
                   "top-content line": ("content_leaky", "content_gated"),
                   "highest-severity line": ("severity_leaky", "severity_gated"),
                   "Claude zero-shot": ("claude_leaky", "claude_gated"),
                   "Llama-3.3-70B zero-shot": ("llama70b_leaky", "llama70b_gated")}
SEED = 42
BOOT_N = 10_000


def read_jsonl(path: Path) -> list:
    """One record per incident id (a resumed run can append a duplicate; last wins)."""
    rows = {}
    for line in path.read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            rows[rec["id"]] = rec
    return list(rows.values())


def ratio_stats(leaky: list, gated: list) -> dict:
    a, b = np.asarray(leaky, float), np.asarray(gated, float)
    ratio = lambda x, y, axis=-1: x.mean(axis=axis) / y.mean(axis=axis)
    diff = lambda x, y, axis=-1: x.mean(axis=axis) - y.mean(axis=axis)
    out = {"n": len(a), "leaky_mean": round(float(a.mean()), 4), "gated_mean": round(float(b.mean()), 4),
           "inflation_ratio": round(float(a.mean() / b.mean()), 3),
           "inflation_difference": round(float(a.mean() - b.mean()), 4)}
    for method in ("percentile", "BCa"):
        for name, stat in (("", ratio), ("_difference", diff)):
            ci = bootstrap((a, b), stat, paired=True, vectorized=True, n_resamples=BOOT_N,
                           method=method, random_state=np.random.default_rng(SEED)).confidence_interval
            out[f"ci95{name}_{method.lower()}"] = [round(float(ci.low), 4 if name else 3), round(float(ci.high), 4 if name else 3)]
    return out


def paired(rows: list, leaky_key, gated_key) -> tuple:
    pairs = [(leaky_key(r), gated_key(r)) for r in rows]
    pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
    return [x for x, _ in pairs], [y for _, y in pairs]


def session_summary() -> dict:
    """Every reader under every judge, from the one-session files."""
    by_judge = {}
    for f in sorted((RESULTS / "multi_judge").glob("judged_*.jsonl")):
        rows = read_jsonl(f)
        table = {}
        for label, (leaky_key, gated_key) in SESSION_READERS.items():
            leaky, gated = paired(rows, lambda r: r.get(leaky_key), lambda r: r.get(gated_key))
            if leaky:
                table[label] = ratio_stats(leaky, gated)
        by_judge[f.stem.replace("judged_", "")] = table
    if HEADLINE_JUDGE not in by_judge:
        raise SystemExit(f"no judged_{HEADLINE_JUDGE}.jsonl under {RESULTS / 'multi_judge'}")
    return {"judge": "claude-haiku-5-5", "boot_n": BOOT_N, "seed": SEED, "readers": by_judge[HEADLINE_JUDGE],
            "pipeline_by_judge": {j: t["pipeline"] for j, t in by_judge.items() if "pipeline" in t},
            "readers_by_judge": by_judge}


def main():
    report(session_summary())


def report(summary: dict):
    out = RESULTS / "inflation_summary.json"
    out.write_text(json.dumps(summary, indent=2))
    lines = []
    for judge, table in summary["readers_by_judge"].items():
        lines.append(f"judge {judge}")
        for name, s in table.items():
            lines.append(f"  {name:<26} n={s['n']:<4} {s['leaky_mean']:.3f}/{s['gated_mean']:.3f} = "
                         f"{s['inflation_ratio']:.2f}x  pct {s['ci95_percentile']}  BCa {s['ci95_bca']}   "
                         f"diff {s['inflation_difference']:+.3f}  pct {s['ci95_difference_percentile']}")
    (RESULTS / "inflation_summary.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"Written: {out.relative_to(RESEARCH.parent) if out.is_relative_to(RESEARCH.parent) else out}")


if __name__ == "__main__":
    main()
