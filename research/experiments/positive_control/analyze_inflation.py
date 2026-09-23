#!/usr/bin/env python3
"""
Inflation ratios (leaky / gated mean judge score) with two bootstrap CIs.

The ratio of two means has small-sample bias and the percentile bootstrap
under-covers for it, so every ratio is reported with both the percentile
interval used in the original runs and the bias-corrected and accelerated
(BCa) interval (Efron 1987), from the same 10,000 paired resamples of
incidents.  Neither interval propagates judge stochasticity; see
research/results/positive_control/judge_noise.json for that component.

Readers (identical 197 paired incidents):
  pipeline (original)        positive_control/checkpoint.jsonl (two judge sessions)
  pipeline (single session)  positive_control/single_session/  (both arms judged together)
  random / content / severity line   experiments/trivial_baseline
  GPT-4o-mini / Llama-3.3-70B zero-shot experiments/second_system_leakage
and, when present, every judge in positive_control/multi_judge/judged_*.jsonl.

Usage:  python analyze_inflation.py   -> results/positive_control/inflation_summary.json
"""

import json
from pathlib import Path

import numpy as np
from scipy.stats import bootstrap

RESEARCH = Path(__file__).resolve().parents[2]
RESULTS = RESEARCH / "results" / "positive_control"
EXPERIMENTS = RESEARCH / "experiments"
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
    stat = lambda x, y, axis=-1: x.mean(axis=axis) / y.mean(axis=axis)
    out = {"n": len(a), "leaky_mean": round(float(a.mean()), 4), "gated_mean": round(float(b.mean()), 4),
           "inflation_ratio": round(float(a.mean() / b.mean()), 3)}
    for method in ("percentile", "BCa"):
        ci = bootstrap((a, b), stat, paired=True, vectorized=True, n_resamples=BOOT_N,
                       method=method, random_state=np.random.default_rng(SEED)).confidence_interval
        out[f"ci95_{method.lower()}"] = [round(float(ci.low), 3), round(float(ci.high), 3)]
    return out


PAIRED_IDS: set = set()   # the pipeline's 197 paired incidents; every reader is restricted to them


def paired(rows: list, leaky_key, gated_key) -> tuple:
    pairs = [(leaky_key(r), gated_key(r)) for r in rows if not PAIRED_IDS or r["id"] in PAIRED_IDS]
    pairs = [(x, y) for x, y in pairs if x is not None and y is not None]
    return [x for x, _ in pairs], [y for _, y in pairs]


def main():
    readers = {}

    pc = read_jsonl(RESULTS / "checkpoint.jsonl")
    PAIRED_IDS.update(r["id"] for r in pc if r["v1_score"] is not None and r["v2_score"] is not None)
    readers["pipeline (original, two sessions)"] = paired(pc, lambda r: r["v1_score"], lambda r: r["v2_score"])
    ss = read_jsonl(RESULTS / "single_session" / "singlesession_checkpoint.jsonl")
    readers["pipeline (single session)"] = paired(ss, lambda r: r["v1_score"], lambda r: r["v2_score"])

    tb = read_jsonl(EXPERIMENTS / "trivial_baseline" / "data" / "checkpoint.jsonl")
    for name, label in (("random", "random line"), ("content", "top-content line"),
                        ("severity", "highest-severity line")):
        readers[label] = paired(tb, lambda r, n=name: r["scores"][n]["leaky"],
                                lambda r, n=name: r["scores"][n]["gated"])
    for fname, label in (("checkpoint_gpt4o_mini.jsonl", "GPT-4o-mini zero-shot"),
                         ("checkpoint_llama70b.jsonl", "Llama-3.3-70B zero-shot")):
        rows = read_jsonl(EXPERIMENTS / "second_system_leakage" / "data" / fname)
        readers[label] = paired(rows, lambda r: r["leaky_score"], lambda r: r["gated_score"])

    summary = {"judge": "gpt-4o-mini (T=0)", "boot_n": BOOT_N, "seed": SEED,
               "readers": {k: ratio_stats(*v) for k, v in readers.items()}}

    # Positive control re-judged by every judge family in one session.
    mj_dir = RESULTS / "multi_judge"
    if mj_dir.exists():
        summary["pipeline_by_judge"] = {}
        for f in sorted(mj_dir.glob("judged_*.jsonl")):
            rows = read_jsonl(f)
            leaky, gated = paired(rows, lambda r: r.get("leaky"), lambda r: r.get("gated"))
            if leaky:
                summary["pipeline_by_judge"][f.stem.replace("judged_", "")] = ratio_stats(leaky, gated)

    out = RESULTS / "inflation_summary.json"
    out.write_text(json.dumps(summary, indent=2))
    for section in ("readers", "pipeline_by_judge"):
        for name, s in summary.get(section, {}).items():
            print(f"{name:<36} n={s['n']:<4} {s['leaky_mean']:.3f}/{s['gated_mean']:.3f} = "
                  f"{s['inflation_ratio']:.2f}x  pct {s['ci95_percentile']}  BCa {s['ci95_bca']}")
    print(f"Written: {out}")


if __name__ == "__main__":
    main()
