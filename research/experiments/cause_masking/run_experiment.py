#!/usr/bin/env python3
"""
Cause masking: how much of the leaky-minus-gated gap does the cause's own wording carry?

The 200 leaky logs are altered in two ways, and nothing else is changed:
  words  every content word of the documented root cause (the set E counts:
         lower-cased words of 4+ letters minus the stopwords of check_log_leakage)
         is replaced by the fixed token [redacted], matched case-insensitively
         on the same maximal letter runs E reads; every other character stays,
         so timestamps, levels, services and trace ids are untouched
  lines  every line holding at least one such word is deleted
E of both masked sets is verified to be 0 here.  Where a cause word is itself a
level word (for example "critical"), it is masked like any other: E of the masked
logs would otherwise not be 0; the count is recorded.

Steps (outputs in results/cause_masking/, or under RESULTS_DIR):
  mask  logs_masked_words.jsonl, logs_masked_lines.jsonl and masking.json
  narratives and judging are the shared tools, with the Claude judge only:
            tools/write_narratives.py --set masked_words|masked_lines     (llama3.2:3b)
            tools/judge_tables.py --table cause_masking --judge claude
  agg   paired statistics against the stored leaky and gated scores -> cause_masking.json

Usage:
  python run_experiment.py --phase mask
  python run_experiment.py --phase agg
  python run_experiment.py --self-check
"""

import argparse
import json
import os
import re
import statistics
import sys
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
sys.path.insert(0, str(RESEARCH / "tools"))
from check_log_leakage import content_words, leakage_ratio  # noqa: E402

INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
OUT = RESULTS / "cause_masking"
SESSION = RESULTS / "positive_control" / "multi_judge" / "judged_claude.jsonl"    # leaky and gated scores
TOKEN = "[redacted]"
KINDS = ("words", "lines")
LEVELS = {"warn", "warning", "info", "fatal", "debug", "critical", "error"}
SHORT = 5                                                # "fewer than 5 lines" left
SEED = 42
BOOT_N = 10_000
# reader -> (label, its leaky and gated field in the session file, its field on a masked arm)
READERS = {"pipeline": ("pipeline", "leaky", "gated"),
           "random": ("random line", "random_leaky", "random_gated"),
           "content": ("top-content line", "content_leaky", "content_gated"),
           "severity": ("highest-severity line", "severity_leaky", "severity_gated")}


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def synthetic_ids() -> list:
    ids = sorted(d.name for d in INCIDENT_DIR.glob("incident_*")
                 if not json.loads((d / "ground_truth.json").read_text()).get("logs_available"))
    assert len(ids) == 200, f"expected the 200 synthetic incidents, found {len(ids)}"
    return ids


def mask_words(logs: str, words: set) -> tuple:
    """(logs with every cause word replaced, number replaced, number of level words replaced)."""
    hits = []

    def sub(m):
        if m.group().lower() not in words:
            return m.group()
        hits.append(m.group().lower())
        return TOKEN

    return re.sub(r"[A-Za-z]{4,}", sub, logs), len(hits), sum(h in LEVELS for h in hits)


def remove_lines(logs: str, words: set) -> tuple:
    """(logs without the lines that hold a cause word, number of lines removed)."""
    lines = logs.split("\n")
    kept = [l for l in lines if not content_words(l) & words]
    return "\n".join(kept), sum(1 for l in lines if l.strip()) - sum(1 for l in kept if l.strip())


def nonempty(text: str) -> int:
    return sum(1 for l in text.splitlines() if l.strip())


def phase_mask():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = {k: [] for k in KINDS}
    for i in synthetic_ids():
        truth = json.loads((INCIDENT_DIR / i / "ground_truth.json").read_text())["root_cause"]
        leaky = (INCIDENT_DIR / i / "logs_leaky.txt").read_text()
        words = content_words(truth)
        e_orig = leakage_ratio(truth, leaky)
        masked, n_words, n_levels = mask_words(leaky, words)
        removed, n_removed = remove_lines(leaky, words)
        for kind, logs, extra in (("words", masked, {"words_replaced": n_words, "level_words_replaced": n_levels}),
                                  ("lines", removed, {"lines_removed": n_removed})):
            rows[kind].append({"id": i, "logs": logs, "lines_original": nonempty(leaky), "lines_left": nonempty(logs),
                               "E_original": round(e_orig, 4), "E_masked": round(leakage_ratio(truth, logs), 4), **extra})
    for kind in KINDS:
        assert all(r["E_masked"] == 0 for r in rows[kind]), f"E of the {kind} logs is not 0"
        with open(OUT / f"logs_masked_{kind}.jsonl", "w") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in rows[kind])
    w, l = rows["words"], rows["lines"]
    summary = {"n": len(w), "token": TOKEN,
               "E_original_mean": round(statistics.mean(r["E_original"] for r in w), 4),
               "E_masked_words_max": max(r["E_masked"] for r in w), "E_masked_lines_max": max(r["E_masked"] for r in l),
               "lines_original_mean": round(statistics.mean(r["lines_original"] for r in w), 2),
               "words": {"replacements_mean": round(statistics.mean(r["words_replaced"] for r in w), 2),
                         "incidents_with_a_level_word_masked": sum(r["level_words_replaced"] > 0 for r in w),
                         "level_words_masked": sum(r["level_words_replaced"] for r in w)},
               "lines": {"removed_mean": round(statistics.mean(r["lines_removed"] for r in l), 2),
                         "removed_median": statistics.median(r["lines_removed"] for r in l),
                         "lines_left_mean": round(statistics.mean(r["lines_left"] for r in l), 2),
                         f"incidents_with_fewer_than_{SHORT}_lines": sum(r["lines_left"] < SHORT for r in l),
                         "incidents_with_no_line_left": sum(r["lines_left"] == 0 for r in l)}}
    (OUT / "masking.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


# ------------------------------------------------------------ analysis ---
def boot_indices(n: int) -> np.ndarray:
    return np.random.default_rng(SEED).integers(0, n, size=(BOOT_N, n))


def interval(x) -> list:
    return [round(float(v), 4) for v in np.percentile(x, [2.5, 97.5])]


def compare(leaky, masked, gated) -> dict:
    """Means, the two paired differences and the share of the gap the masking removes, over incidents."""
    a, m, g = (np.asarray(x, float) for x in (leaky, masked, gated))
    idx = boot_indices(len(a))
    A, M, G = a[idx].mean(1), m[idx].mean(1), g[idx].mean(1)
    gap = a.mean() - g.mean()
    out = {"n": len(a), "leaky_mean": round(float(a.mean()), 4), "masked_mean": round(float(m.mean()), 4),
           "gated_mean": round(float(g.mean()), 4), "gap_leaky_minus_gated": round(float(gap), 4),
           "gap_ci95": interval(A - G),
           "leaky_minus_masked": round(float(a.mean() - m.mean()), 4), "leaky_minus_masked_ci95": interval(A - M),
           "masked_minus_gated": round(float(m.mean() - g.mean()), 4), "masked_minus_gated_ci95": interval(M - G)}
    # undefined when a resample has no gap; the gap is positive in every resample of these data, checked below
    with np.errstate(divide="ignore", invalid="ignore"):
        shares = (A - M) / (A - G)
    out["share_of_gap_removed"] = round(float((a.mean() - m.mean()) / gap), 4)
    out["share_of_gap_removed_ci95"] = interval(shares[np.isfinite(shares)])
    out["resamples_without_a_gap"] = int((~np.isfinite(shares)).sum() + (A - G <= 0).sum())
    return out


def phase_agg():
    session = read_jsonl(SESSION)
    judged = read_jsonl(OUT / "judged_claude.jsonl")
    ids = synthetic_ids()
    masked = {k: read_jsonl(OUT / f"logs_masked_{k}.jsonl") for k in KINDS}
    pred = {k: read_jsonl(OUT / f"predictions_masked_{k}.jsonl") for k in KINDS}
    e_orig = {i: masked["words"][i]["E_original"] for i in ids}
    report = {"judge": "claude-haiku-5-5", "judge_models_returned": sorted({r.get("judge_model") or "none" for r in judged.values()}),
              "n_incidents": len(ids), "bootstrap": BOOT_N, "seed": SEED, "resampling": "incidents, paired",
              "masking": json.loads((OUT / "masking.json").read_text()), "readers": {}, "failed": {}}
    for kind in KINDS:
        p = pred[kind]
        text = lambda i: (p[i]["narrative"] if i in p else "")
        report["failed"][kind] = {
            "no_prediction_stored": sum(i not in p for i in ids),
            "empty_narrative": sum(len(text(i).strip()) < 5 for i in ids),
            "pipeline_error": sum(bool(p[i].get("pipeline_error")) for i in ids if i in p),
            "parse_errors_recorded": sum(bool(p[i].get("parse_error_text")) for i in ids if i in p),
            "parsed_no_line": sum(not p[i]["parse_stats"].get("parsed_lines") for i in ids if i in p),
            "no_line_in_the_log": sum(masked[kind][i]["lines_left"] == 0 for i in ids),
            "unscored": sum(judged.get(i, {}).get(f"{r}_masked_{kind}") is None for i in ids for r in READERS)}
    for r, (label, leaky_key, gated_key) in READERS.items():
        table = {}
        for kind in KINDS:
            key = f"{r}_masked_{kind}"
            rows = [i for i in ids if all(x is not None for x in (session.get(i, {}).get(leaky_key),
                                                                  session.get(i, {}).get(gated_key),
                                                                  judged.get(i, {}).get(key)))]
            if len(rows) != len(ids):
                raise SystemExit(f"{label}, {kind}: {len(ids) - len(rows)} incidents lack a stored or a masked score")
            table[kind] = compare([session[i][leaky_key] for i in rows], [judged[i][key] for i in rows],
                                  [session[i][gated_key] for i in rows])
            rho, p = spearmanr([e_orig[i] for i in rows], [judged[i][key] for i in rows])
            table[kind]["spearman_E_masked_score"] = {"rho": round(float(rho), 4), "p": float(p)}
        rho, p = spearmanr([e_orig[i] for i in ids], [session[i][leaky_key] for i in ids])
        table["spearman_E_leaky_score"] = {"rho": round(float(rho), 4), "p": float(p)}
        report["readers"][label] = table
    (OUT / "cause_masking.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


def self_check():
    words = content_words("Misconfiguration in cluster resource management caused services to reserve CPU/RAM")
    logs = "2024-01-01 10:00:00 [WARNING] api: Cluster RESOURCE high, reserve 95%\n2024-01-01 10:00:01 [INFO] db: ok\n"
    masked, n, _ = mask_words(logs, words)
    assert masked == "2024-01-01 10:00:00 [WARNING] api: [redacted] [redacted] high, [redacted] 95%\n2024-01-01 10:00:01 [INFO] db: ok\n", masked
    assert n == 3 and leakage_ratio("cluster resource", masked) == 0
    kept, removed = remove_lines(logs, words)
    assert kept == "2024-01-01 10:00:01 [INFO] db: ok\n" and removed == 1
    assert mask_words("x [CRITICAL] y", {"critical"}) == ("x [[redacted]] y", 1, 1)
    c = compare([0.8] * 20, [0.5] * 20, [0.2] * 20)
    assert c["share_of_gap_removed"] == 0.5 and c["share_of_gap_removed_ci95"] == [0.5, 0.5]
    print("self-check passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--phase", choices=["mask", "agg"])
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    self_check()
    if args.phase == "mask":
        phase_mask()
    elif args.phase == "agg":
        phase_agg()
    elif not args.self_check:
        ap.error("pass --phase or --self-check")


if __name__ == "__main__":
    main()
