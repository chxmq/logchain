#!/usr/bin/env python3
"""
Analyze filled human-evaluation sheets against the answer key.

Reads every rating_sheet_rater_*.csv in this folder, de-anonymizes
slots via answer_key.json, and reports:

  - per-condition human accuracy and partial credit, both on the per-item
    MEDIAN of the raters (denominator = items), and the mean over ALL
    individual ratings (denominator = items x raters)
  - the raw condition x rating count matrix behind those figures
  - Fleiss' kappa across raters (per condition and overall), plus the
    ordinal-appropriate statistics: mean pairwise quadratic-weighted Cohen's
    kappa (Cohen 1968) and Krippendorff's alpha (interval metric)
  - Spearman correlation between mean human rating and each LLM judge's
    similarity score, with an incident-clustered bootstrap 95% CI (the three
    conditions of one incident are not independent)

The judges' scores are those of the texts the raters read (rating_sheet.csv):
one session per judge over the 150 rated texts (judged_<judge>.jsonl,
tools/judge_tables.py --table human_evaluation).  The human-versus-judge section
is written when all three files exist; the rater statistics do not depend on them.

Writes research/results/human_evaluation/human_eval_analysis.json
(RESULTS_DIR moves the results folder).

Usage:
  uv run --with scipy python research/experiments/human_evaluation/analyze_human_eval.py
"""

import csv
import itertools
import json
import os
import random
import statistics
from collections import defaultdict
from pathlib import Path

try:
    from scipy.stats import spearmanr
except ImportError:
    raise SystemExit("scipy required: uv run --with scipy python research/experiments/human_evaluation/analyze_human_eval.py")

HERE = Path(__file__).parent
EVAL_DIR = HERE
# each judge's scores of the rated texts
JUDGE_DIR = Path(os.environ.get("RESULTS_DIR", HERE.parents[1] / "results")) / "human_evaluation"
SESSION_FILE = {"claude": "judged_claude.jsonl", "llama": "judged_llama.jsonl", "qwen": "judged_qwen.jsonl"}
OUT_FILE = JUDGE_DIR / "human_eval_analysis.json"
CATEGORIES = (0, 1, 2)
SEED = 42
BOOT_N = 10_000


def fleiss_kappa(matrix: list) -> float:
    """matrix[i][c] = number of raters assigning category c to item i.
    Standard Fleiss' kappa; returns float('nan') for degenerate input."""
    n_items = len(matrix)
    if n_items == 0:
        return float("nan")
    n_raters = sum(matrix[0])
    p_j = [sum(row[c] for row in matrix) / (n_items * n_raters) for c in range(len(CATEGORIES))]
    p_i = [
        (sum(x * x for x in row) - n_raters) / (n_raters * (n_raters - 1))
        for row in matrix
    ]
    p_bar = statistics.mean(p_i)
    p_e = sum(p * p for p in p_j)
    if p_e == 1.0:
        return float("nan")
    return (p_bar - p_e) / (1 - p_e)


def weighted_kappa(a: list, b: list, power: int) -> float:
    """Cohen's weighted kappa for two raters on the 0/1/2 scale;
    power=1 linear, power=2 quadratic disagreement weights."""
    k = len(CATEGORIES)
    n = len(a)
    obs = [[0.0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[x][y] += 1 / n
    pa = [sum(obs[i][j] for j in range(k)) for i in range(k)]
    pb = [sum(obs[i][j] for i in range(k)) for j in range(k)]
    w = [[(abs(i - j) / (k - 1)) ** power for j in range(k)] for i in range(k)]
    do = sum(w[i][j] * obs[i][j] for i in range(k) for j in range(k))
    de = sum(w[i][j] * pa[i] * pb[j] for i in range(k) for j in range(k))
    return 1 - do / de if de else float("nan")


def krippendorff_alpha_interval(units: list) -> float:
    """Krippendorff's alpha, interval metric, for complete data
    (units = list of per-item rating lists)."""
    values = [v for u in units for v in u]
    n = len(values)
    d_o = sum(sum((x - y) ** 2 for x, y in itertools.permutations(u, 2)) / (len(u) - 1)
              for u in units) / n
    d_e = sum((x - y) ** 2 for x, y in itertools.permutations(values, 2)) / (n * (n - 1))
    return 1 - d_o / d_e if d_e else float("nan")


def clustered_spearman_ci(pairs: list) -> tuple:
    """pairs = [(incident, human, judge)]; bootstrap resampling incidents."""
    by_inc = defaultdict(list)
    for inc, h, j in pairs:
        by_inc[inc].append((h, j))
    incs = sorted(by_inc)
    rng = random.Random(SEED)
    rhos = []
    for _ in range(BOOT_N):
        sample = [p for inc in rng.choices(incs, k=len(incs)) for p in by_inc[inc]]
        rho = spearmanr([h for h, _ in sample], [j for _, j in sample])[0]
        if rho == rho:
            rhos.append(rho)
    rhos.sort()
    return rhos[int(0.025 * len(rhos))], rhos[int(0.975 * len(rhos)) - 1]


def load_ratings() -> tuple:
    """({(incident, condition): [rating per rater]}, sheets): the raters' 0/1/2 ratings, slots de-anonymized."""
    key = json.loads((EVAL_DIR / "answer_key.json").read_text())["incidents"]
    sheets = sorted(EVAL_DIR.glob("rating_sheet_rater_*.csv"))
    if not sheets:
        raise SystemExit(f"No filled sheets (rating_sheet_rater_<letter>.csv) in {EVAL_DIR}")
    ratings: dict = defaultdict(list)
    for sheet in sheets:
        with open(sheet) as fh:
            for row in csv.DictReader(fh):
                inc = row["incident_id"]
                if inc not in key:
                    continue
                for slot in "ABC":
                    raw = (row.get(f"rating_{slot}") or "").strip()
                    if raw not in {"0", "1", "2"}:
                        continue
                    ratings[(inc, key[inc][slot])].append(int(raw))
    return ratings, sheets


def judge_scores(judge: str) -> dict:
    """{incident: {condition: score}} of one judge over the rated texts."""
    rows = (json.loads(l) for l in (JUDGE_DIR / SESSION_FILE[judge]).read_text().splitlines() if l.strip())
    return {r["id"]: {c: r.get(c) for c in ("zero_shot", "baseline", "rag")} for r in rows}


def main():
    ratings, sheets = load_ratings()
    print(f"Raters: {[s.stem.replace('rating_sheet_', '') for s in sheets]}")

    n_raters = len(sheets)
    complete = {k: v for k, v in ratings.items() if len(v) == n_raters}
    dropped = len(ratings) - len(complete)
    if dropped:
        print(f"⚠ {dropped} item-condition pairs missing ratings from some rater — excluded")

    report = {"raters": n_raters, "items": len(complete), "conditions": {},
              "note": "full/partial use the per-item median of the raters "
                      "(denominator = items); mean_all_ratings averages every "
                      "individual rating (denominator = items x raters)"}
    conditions = sorted({c for _, c in complete})
    print("\nfull/partial: per-item MEDIAN of raters (denominator = items); "
          "mean: over ALL individual ratings")
    print(f"{'condition':<12} {'n':>4} {'full(=2)':>9} {'partial(>=1)':>12} {'mean':>6} "
          f"{'kappa':>7}   ratings 0/1/2")
    for cond in conditions:
        items = [(k, v) for k, v in complete.items() if k[1] == cond]
        flat = [r for _, v in items for r in v]
        acc = sum(1 for _, v in items if statistics.median(v) == 2) / len(items)
        partial = sum(1 for _, v in items if statistics.median(v) >= 1) / len(items)
        matrix = [[v.count(c) for c in CATEGORIES] for _, v in items]
        kappa = fleiss_kappa(matrix)
        counts = [flat.count(c) for c in CATEGORIES]
        print(f"{cond:<12} {len(items):>4} {acc:>9.1%} {partial:>12.1%} "
              f"{statistics.mean(flat):>6.2f} {kappa:>7.3f}   {counts[0]}/{counts[1]}/{counts[2]}")
        report["conditions"][cond] = {
            "n_items": len(items), "full_median": acc, "partial_median": partial,
            "mean_all_ratings": statistics.mean(flat), "fleiss_kappa": kappa,
            "rating_counts_0_1_2": counts,
            "median_counts_0_1_2": [sum(1 for _, v in items if statistics.median(v) == c)
                                    for c in CATEGORIES]}

    overall_matrix = [[v.count(c) for c in CATEGORIES] for v in complete.values()]
    report["fleiss_kappa"] = fleiss_kappa(overall_matrix)
    print(f"\nOverall Fleiss' kappa: {report['fleiss_kappa']:.3f} "
          f"({n_raters} raters, {len(complete)} item-condition pairs)")

    # Ordinal-appropriate agreement: the rubric is 0 < 1 < 2, so a 0-vs-2
    # disagreement should cost more than 1-vs-2.
    keys = sorted(complete)
    pairwise = {"linear": [], "quadratic": []}
    for r1, r2 in itertools.combinations(range(n_raters), 2):
        a = [complete[k][r1] for k in keys]
        b = [complete[k][r2] for k in keys]
        pairwise["linear"].append(weighted_kappa(a, b, 1))
        pairwise["quadratic"].append(weighted_kappa(a, b, 2))
    report["weighted_kappa_pairwise"] = pairwise
    report["weighted_kappa_mean"] = {w: statistics.mean(v) for w, v in pairwise.items()}
    report["krippendorff_alpha_interval"] = krippendorff_alpha_interval([complete[k] for k in keys])
    print(f"Mean pairwise weighted kappa: linear {report['weighted_kappa_mean']['linear']:.3f}, "
          f"quadratic {report['weighted_kappa_mean']['quadratic']:.3f} "
          f"(pairs: {', '.join(f'{x:.3f}' for x in pairwise['quadratic'])})")
    print(f"Krippendorff's alpha (interval): {report['krippendorff_alpha_interval']:.3f}")

    # Human vs LLM-judge agreement
    missing = [f for f in SESSION_FILE.values() if not (JUDGE_DIR / f).exists()]
    if missing:
        print(f"no human-versus-judge section: {missing} not found under {JUDGE_DIR} "
              f"(tools/judge_tables.py --table human_evaluation)")
    for judge in ([] if missing else SESSION_FILE):
        by_id = judge_scores(judge)
        humans, llms, pairs = [], [], []
        for (inc, cond), votes in complete.items():
            llm = by_id.get(inc, {}).get(cond)
            if llm is None:
                continue
            humans.append(statistics.mean(votes))
            llms.append(llm)
            pairs.append((inc, statistics.mean(votes), llm))
        if len(humans) >= 10:
            rho, p = spearmanr(humans, llms)
            lo, hi = clustered_spearman_ci(pairs)
            report.setdefault("human_vs_judge", {})[judge] = {
                "spearman_rho": rho, "p_iid": p, "n": len(humans),
                "n_incidents": len({i for i, _, _ in pairs}),
                "rho_ci95_incident_clustered": [lo, hi]}
            print(f"Human vs {judge} judge: Spearman rho={rho:.3f} (p={p:.2g}, n={len(humans)}; "
                  f"incident-clustered 95% CI [{lo:.3f}, {hi:.3f}])")

    report["source"] = "ratings: experiments/human_evaluation/rating_sheet_rater_*.csv with answer_key.json"
    if "human_vs_judge" in report:
        report["source"] += ("; judge scores: "
                             + ", ".join(f"results/human_evaluation/{SESSION_FILE[j]}" for j in SESSION_FILE))
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(report, indent=2))
    print(f"Written: {OUT_FILE}")


if __name__ == "__main__":
    main()
