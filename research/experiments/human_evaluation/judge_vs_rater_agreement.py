#!/usr/bin/env python3
"""
Do the judges agree with the raters as well as the raters agree with each other, and what
does a judge's score mean in the raters' terms?

Agreement is Spearman's rho over the 150 rated texts (50 incidents x 3 conditions).
  rater-to-rater   mean rho over the three pairs of raters
  judge-to-rater   mean rho between the judge's score and each rater's rating
  difference       rater-to-rater minus judge-to-rater; negative: the judge agrees with a
                   rater more than another rater does.  A judge uses about twenty score levels
                   and a rater three, so ties alone keep two raters below a judge and a rater
The interval is the 95% percentile interval of 10,000 incident-level resamples
(seed 42): the three texts of an incident are drawn together.  When it includes
zero, the two cannot be told apart at this sample.

The same is computed with the rater count matched: one rater against the mean of
the other two, and a judge against the mean of two raters.  Per condition, the
raters' mean rating, their mean pairwise rho and each judge's mean score and
mean rho with a rater are listed beside each other (within-condition rho has
50 items and no interval).

Two flaws of the rated set are checked by leaving them out together (92 texts of
46 incidents, key "flaws_left_out").  The predictions with retrieval mention a past
incident, so a rater could recognize that condition; and the sheets show another cause
than ground_truth.json for four incidents (tools/judge_tables.py, rated_causes).  The
judges compared with the cause in the sheets, as the raters did.

"score_bands" counts, for low, middle and high scores of each judge, how many texts most
raters found at least partly correct and how many they found correct.

Needs the judges' scores of the rated texts (tools/judge_tables.py --table
human_evaluation, one judged_<judge>.jsonl per judge).
Usage: python judge_vs_rater_agreement.py  -> results/human_evaluation/judge_vs_rater_agreement.json
       (RESULTS_DIR moves the results folder)
"""

import itertools
import json
import random
import statistics
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.stats import rankdata

import analyze_human_eval as ahe

SEED = ahe.SEED
BOOT_N = ahe.BOOT_N
CONDITIONS = ("zero_shot", "baseline", "rag")
OTHER_CAUSE = {"incident_002", "incident_012", "incident_072", "incident_089"}  # the sheets show another cause than ground_truth.json
BANDS = (("below 0.1", 0.0, 0.1), ("0.1 to 0.5", 0.1, 0.5), ("0.5 or more", 0.5, 1.01))
OUT_FILE = ahe.JUDGE_DIR / "judge_vs_rater_agreement.json"


def rho(x, y) -> float:
    rx, ry = rankdata(x), rankdata(y)
    if rx.std() == 0 or ry.std() == 0:
        return float("nan")
    return float(np.corrcoef(rx, ry)[0, 1])


def agreement(R: np.ndarray, J: np.ndarray) -> dict:
    """R: items x raters, J: items.  Rater-to-rater and judge-to-rater rho, plain and rater-count matched."""
    k = R.shape[1]
    rr = statistics.mean(rho(R[:, a], R[:, b]) for a, b in itertools.combinations(range(k), 2))
    jr = statistics.mean(rho(J, R[:, a]) for a in range(k))
    rr_matched = statistics.mean(rho(R[:, a], np.delete(R, a, axis=1).mean(axis=1)) for a in range(k))
    jr_matched = statistics.mean(rho(J, R[:, list(pair)].mean(axis=1)) for pair in itertools.combinations(range(k), k - 1))
    return {"rater_to_rater": rr, "judge_to_rater": jr, "difference": rr - jr,
            "rater_to_mean_of_others": rr_matched, "judge_to_mean_of_raters": jr_matched,
            "difference_matched": rr_matched - jr_matched}


def resample(items: list, R: np.ndarray, J: np.ndarray) -> tuple:
    """(observed agreement, {statistic: its values over the incident-level resamples})."""
    rows_of = defaultdict(list)
    for n, (i, _) in enumerate(items):
        rows_of[i].append(n)
    incidents = sorted(rows_of)
    rng = random.Random(SEED)
    boot = defaultdict(list)
    for _ in range(BOOT_N):
        idx = [n for i in rng.choices(incidents, k=len(incidents)) for n in rows_of[i]]
        stats = agreement(R[idx], J[idx])
        if all(v == v for v in stats.values()):
            for name, v in stats.items():
                boot[name].append(v)
    return agreement(R, J), dict(boot)


def score_bands(R: np.ndarray, J: np.ndarray) -> dict:
    """Per band of the judge's score: the texts, and those whose median rating is at least 1 (partly correct) and 2 (correct)."""
    median = np.median(R, axis=1)
    out = {}
    for name, lo, hi in BANDS:
        m = median[(J >= lo) & (J < hi)]
        out[name] = {"n": len(m), "at_least_partly_correct": int((m >= 1).sum()), "correct": int((m == 2).sum())}
    return out


def self_check():
    b = score_bands(np.array([[0, 0, 1], [1, 1, 0], [2, 2, 1], [0, 0, 0]], float), np.array([0.05, 0.1, 0.5, 0.6]))
    assert b["below 0.1"] == {"n": 1, "at_least_partly_correct": 0, "correct": 0}
    assert b["0.1 to 0.5"]["at_least_partly_correct"] == 1 and b["0.5 or more"] == {"n": 2, "at_least_partly_correct": 1, "correct": 1}


def main():
    self_check()
    missing = [f for f in ahe.SESSION_FILE.values() if not (ahe.JUDGE_DIR / f).exists()]
    if missing:
        raise SystemExit(f"{missing} not found under {ahe.JUDGE_DIR}: judge the rated texts first "
                         f"(tools/judge_tables.py --table human_evaluation --judge claude|llama|qwen)")
    ratings, sheets = ahe.load_ratings()
    n_raters = len(sheets)
    items = sorted(k for k, v in ratings.items() if len(v) == n_raters)
    R = np.array([ratings[k] for k in items], float)
    incidents = sorted({i for i, _ in items})
    kept = [n for n, (i, c) in enumerate(items) if c != "rag" and i not in OTHER_CAUSE]
    left_out = {"n_items": len(kept), "n_incidents": len({items[n][0] for n in kept}), "judges": {}}

    J_of = {}
    for judge in ahe.SESSION_FILE:
        scores = ahe.judge_scores(judge)
        J_of[judge] = np.array([scores[i][c] for i, c in items], float)
        if np.isnan(J_of[judge]).any():
            raise SystemExit(f"{judge}: a rated text has no score; judge it first")
    with ProcessPoolExecutor() as pool:
        runs = {(judge, name): pool.submit(resample, [items[n] for n in sel], R[sel], J[sel])
                for judge, J in J_of.items() for name, sel in (("all", list(range(len(items)))), ("kept", kept))}
        runs = {k: f.result() for k, f in runs.items()}

    report = {"n_items": len(items), "n_incidents": len(incidents), "n_raters": n_raters,
              "boot_n": BOOT_N, "seed": SEED, "statistic": "Spearman rho; incident-level percentile bootstrap",
              "single_ratings_0_1_2": [int((R == c).sum()) for c in ahe.CATEGORIES], "judges": {}}
    for judge, J in J_of.items():
        observed, boot = runs[judge, "all"]
        entry = {name: {"observed": round(observed[name], 6),
                        "ci95": [round(float(np.percentile(boot[name], 2.5)), 6),
                                 round(float(np.percentile(boot[name], 97.5)), 6)]}
                 for name in ("difference", "difference_matched")}
        for name in ("rater_to_rater", "judge_to_rater", "rater_to_mean_of_others", "judge_to_mean_of_raters"):
            entry[name] = round(observed[name], 6)
        for name in ("difference", "difference_matched"):
            lo, hi = entry[name]["ci95"]
            entry[name]["includes_zero"] = lo <= 0 <= hi
        entry["rater_pairs"] = [round(rho(R[:, a], R[:, b]), 6) for a, b in itertools.combinations(range(n_raters), 2)]
        entry["judge_with_each_rater"] = [round(rho(J, R[:, a]), 6) for a in range(n_raters)]
        entry["score_bands"] = score_bands(R, J)
        entry["mean_score"] = round(float(J.mean()), 6)
        entry["by_condition"] = {}
        for c in CONDITIONS:
            sel = [n for n, (_, cond) in enumerate(items) if cond == c]
            entry["by_condition"][c] = {
                "n": len(sel),
                "rater_mean_rating": round(float(R[sel].mean()), 6),
                "judge_mean_score": round(float(J[sel].mean()), 6),
                "rater_to_rater_rho": round(statistics.mean(rho(R[sel, a], R[sel, b])
                                                            for a, b in itertools.combinations(range(n_raters), 2)), 6),
                "judge_to_rater_rho": round(statistics.mean(rho(J[sel], R[sel, a]) for a in range(n_raters)), 6)}
        report["judges"][judge] = entry
        d = entry["difference"]
        print(f"{judge}: raters {entry['rater_to_rater']:.3f}, judge with a rater {entry['judge_to_rater']:.3f}; "
              f"difference {d['observed']:+.3f} {d['ci95']}"
              f"{' (includes zero)' if d['includes_zero'] else ''}; matched {entry['difference_matched']['observed']:+.3f} "
              f"{entry['difference_matched']['ci95']}")
        observed, boot = runs[judge, "kept"]
        lo, hi = (round(float(np.percentile(boot["difference"], q)), 6) for q in (2.5, 97.5))
        left_out["judges"][judge] = {"rater_to_rater": round(observed["rater_to_rater"], 6), "judge_to_rater": round(observed["judge_to_rater"], 6),
                                     "difference": {"observed": round(observed["difference"], 6), "ci95": [lo, hi], "includes_zero": lo <= 0 <= hi}}
        print(f"  {len(kept)} texts, flaws left out: difference {observed['difference']:+.3f} [{lo}, {hi}]{' (includes zero)' if lo <= 0 <= hi else ''}")
    report["flaws_left_out"] = left_out
    report["source"] = ("ratings: experiments/human_evaluation/rating_sheet_rater_*.csv with answer_key.json; judge scores: "
                        + ", ".join(f"results/human_evaluation/{f}" for f in ahe.SESSION_FILE.values()))
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(report, indent=2))
    print(f"Written: {OUT_FILE}")


if __name__ == "__main__":
    main()
