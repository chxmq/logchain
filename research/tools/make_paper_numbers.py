#!/usr/bin/env python3
"""
Every number, results table and figure series of the paper, from research/results/.

Reads the result files (and the incident data for E) and writes into OUT_DIR:

  numbers.json     every statistic, grouped by topic, plus the data series of the paper's figures
  numbers.csv      every number the text states, by name, rounded as printed
  tab_*.csv        the results tables, rounded as printed
  tests.csv        every significance test with its raw and Holm-corrected p

The statistics come from the released analysis scripts, which write their
summaries next to the results (analyze_inflation, compute_dose_response,
analyze_results, e_strata, provider_tier, run_conditions, fold_split_reanalysis,
withheld_cause, same_generator, cause_masking and its other_words_control, repeat_generation,
meaning_check, same_family, rcaeval, parser, analyze_human_eval, judge_vs_rater_agreement,
corpus_checks, check_real_excerpts).  This script reads those summaries; where no summary
holds a statistic it computes it from the per-incident rows (always seeded).

It stops, naming the file, if a result file is missing, if an incident count is not
200, 250, 50, 54 or 360 where the design requires it, if a score is empty, or if
a number the paper relies on is not produced.

Rounding, everywhere: scores, means, differences, correlations and kappas to three
decimals, ratios to two (with a times sign), p-values to three decimals or "< 0.001",
percentages to one decimal, counts with thousands separators.  Half rounds up.

Usage:
  python research/tools/make_paper_numbers.py OUT_DIR
  python research/tools/make_paper_numbers.py --selftest      # formatters only, no results needed
RESULTS_DIR moves the results folder.
"""

import argparse
import csv
import itertools
import json
import math
import os
import platform
import re
import statistics
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np
from scipy.stats import kendalltau, binomtest, mannwhitneyu, spearmanr, wilcoxon

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
RESEARCH = TOOLS.parent
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
os.environ["RESULTS_DIR"] = str(RESULTS)        # analyze_results reads it on import
INCIDENTS = RESEARCH / "data" / "real_incidents"
sys.path.insert(0, str(TOOLS))

JUDGES = ("claude", "llama", "qwen")
CAP = {"claude": "Claude", "llama": "Llama", "qwen": "Qwen"}
JUDGE_LABEL = {"claude": "Claude Haiku 5.5", "llama": "Llama-3.3-70B", "qwen": "Qwen3-32B"}
GATE = 0.35
N_ALL, N_SYN, N_REAL, N_FOLD, N_RCA, N_RATED = 250, 200, 50, 54, 360, 150
BOOT, SEED = 10_000, 42
TIERS = ("E<0.10", "0.10<=E<0.20", "0.20<=E<0.35", "E>=0.35")
TIER_WORD = dict(zip(TIERS, ("TierLow", "TierMid", "TierHigh", "TierTop")))
# readers: summary key in inflation_summary.json -> (word in the number names, label, score field stem in the judged files)
READERS = {"pipeline": ("Pipeline", "LogChain pipeline (3B)", ""),
           "random line": ("Random", "Random line", "random_"),
           "top-content line": ("Content", "Eight frequent words", "content_"),
           "highest-severity line": ("Severity", "First error-level line", "severity_"),
           "Claude zero-shot": ("ZeroShotClaude", "Claude zero-shot", "claude_"),
           "Llama-3.3-70B zero-shot": ("ZeroShotLlama", "Llama-3.3-70B zero-shot", "llama70b_")}
DECOY_WORD = {0: "Zero", 100: "OneHundred", 250: "TwoHundredFifty", 500: "FiveHundred", 750: "SevenHundredFifty",
              1000: "OneThousand"}
STRATUM_LABEL = {"pooled": "all 250 incidents", "synthetic": "synthetic incidents", "real": "real incidents"}
CLASS_WORD = {"code": "Code", "packet loss": "Loss", "socket/delay": "SocketDelay", "cpu/mem/disk": "Resource"}
CLASS_LABEL = {"code": "Code faults", "packet loss": "Packet loss", "socket/delay": "Socket / delay",
               "cpu/mem/disk": "CPU / memory / disk"}


# ------------------------------------------------------------- formatting ---
def rnd(x, d: int) -> Decimal:
    return Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP)


def num(x, d: int = 3) -> str:
    """A plain number; one that rounds to zero carries no sign."""
    r = rnd(x, d)
    return format(r if r else abs(r), "f")


def sgn(x, d: int = 3) -> str:
    r = rnd(x, d)
    return f"+{format(r, 'f')}" if r > 0 else num(x, d)


def ratio(x) -> str:
    return f"{format(rnd(x, 2), 'f')}×"


def pct(x, d: int = 1) -> str:
    return f"{num(100 * x, d)}%"


def cnt(n) -> str:
    return f"{int(n):,}"


def pval(p, bare: bool = False) -> str:
    s = "<0.001" if rnd(p, 3) == 0 or p < 0.0005 else format(rnd(p, 3), "f")
    return s if bare else f"p{s}" if s.startswith("<") else f"p={s}"


def interval(lo, hi, d: int = 3, ratio_fmt: bool = False) -> str:
    """One more decimal when a bound other than 0 would print as 0: the reader must see on which side of 0 it ends."""
    d += any(v and rnd(v, d) == 0 for v in (lo, hi))
    f = (lambda v: format(rnd(v, 2), "f")) if ratio_fmt else (lambda v: num(v, d))
    return f"[{f(lo)}, {f(hi)}]"


LOST_UNDER_HOLM = [("Dose response", "E of the gated logs against the score on them, Llama-3.3-70B"),
                   ("Benchmark scores", "real against synthetic stratum, Claude Haiku 5.5"),
                   ("Evidence and score", "E against the score, synthetic incidents, Llama-3.3-70B"),
                   ("Evidence and score", "E against the score, synthetic incidents, Qwen3-32B"),
                   ("Frequent organizations", "five most frequent organizations against the rest, all 250 incidents, Llama-3.3-70B"),
                   ("Frequent organizations", "five most frequent organizations against the rest, all 250 incidents, Qwen3-32B"),
                   ("Baselines", "zero-shot against pipeline, Claude Haiku 5.5"),
                   ("Baselines", "RAG against pipeline, Qwen3-32B")]


def holm(ps: list) -> list:
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    out, running = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(ps) - rank) * ps[i]))
        out[i] = running
    return out


def selftest():
    assert pct(-0.0394) == "-3.9%" and pct(0.653) == "65.3%"
    assert num(0.1405) == "0.141" and num(-0.0004) == "0.000" and num(-0.039) == "-0.039"
    assert sgn(0.3785) == "+0.379" and sgn(-0.0388) == "-0.039" and sgn(0.0) == "0.000"
    assert ratio(3.702) == "3.70×" and ratio(2.005) == "2.01×"
    assert pval(0.0491) == "p=0.049" and pval(4e-12) == "p<0.001" and pval(0.0004, bare=True) == "<0.001"
    assert pct(0.0) == "0.0%" and cnt(1778) == "1,778"
    assert interval(-0.05358, -0.000438) == "[-0.0536, -0.0004]"
    assert interval(-0.0305, 0.0472) == "[-0.031, 0.047]" and interval(3.345, 4.07, ratio_fmt=True) == "[3.35, 4.07]"
    assert holm([0.01, 0.04, 0.03]) == [0.03, 0.06, 0.06]
    assert cluster_ci([1, 1, 3, 3], ["a", "a", "b", "b"]) == [1.0, 3.0] and cluster_ci([2, 2], ["a", "a"]) == [2.0, 2.0]
    print("selftest ok")


# ------------------------------------------------------------ reading ---
def need(rel: str) -> Path:
    path = RESULTS / rel
    if not path.exists():
        raise SystemExit(f"result file missing: {path}")
    return path


def J(rel: str):
    return json.loads(need(rel).read_text())


def rows(rel: str, key: str = "id") -> dict:
    """Last row per id, as every released reader does."""
    return {r[key]: r for r in (json.loads(l) for l in need(rel).read_text().splitlines() if l.strip())}


# file -> (expected unique ids, id key, fields that must hold a score or text in every row)
LEAF = ("narrative", "line")
PC_FIELDS = (["leaky", "gated", "same_generator"] + [f"{s}_{a}" for s in ("random", "severity", "content", "claude", "llama70b")
                                                     for a in ("leaky", "gated")] + ["random_same_generator"])
EXPECTED = {
    "accuracy/predictions.jsonl": (N_ALL, "id", ["narrative", "line"]),
    "accuracy/judgments.jsonl": (N_ALL, "id", list(JUDGES)),
    "accuracy/predictions_repeat.jsonl": (N_SYN, "id", ["narrative"]),
    "accuracy/repeat_judged_claude.jsonl": (N_SYN, "id", ["gated", "repeat"]),
    "baselines/generations.jsonl": (N_ALL, "id", ["rag_pred"] + [f"zero_{j}" for j in JUDGES]),
    "baselines/fold_split/generations.jsonl": (N_FOLD, "id", []),
    "positive_control/predictions.jsonl": (N_SYN, "id", ["narrative"]),
    "larger_readers/checkpoint_claude.jsonl": (N_SYN, "id", ["leaky_pred", "gated_pred"]),
    "larger_readers/checkpoint_llama70b.jsonl": (N_SYN, "id", ["leaky_pred", "gated_pred"]),
    "same_generator/generation.jsonl": (N_SYN, "id", []),
    "same_generator/predictions.jsonl": (N_SYN, "id", ["narrative"]),
    "simple_readers/checkpoint.jsonl": (N_SYN, "id", ["scores"]),
    "cause_masking/logs_masked_words.jsonl": (N_SYN, "id", ["logs"]),
    "cause_masking/logs_masked_lines.jsonl": (N_SYN, "id", []),      # a log may be empty: every line held a cause word
    "cause_masking/predictions_masked_words.jsonl": (N_SYN, "id", []),
    "cause_masking/predictions_masked_lines.jsonl": (N_SYN, "id", []),
    "cause_masking/judged_claude.jsonl": (N_SYN, "id", [f"{r}_masked_{k}" for r in ("pipeline", "random", "severity", "content")
                                                       for k in ("words", "lines")]),
    "cause_masking/logs_masked_other.jsonl": (N_SYN, "id", ["logs"]),
    "cause_masking/predictions_masked_other.jsonl": (N_SYN, "id", ["narrative"]),
    "repeat_generation/prompts.jsonl": (N_REAL, "id", ["prompt"]),
    "withheld_cause/narratives.jsonl": (N_REAL, "id", []),
    "same_family/checkpoint.jsonl": (N_REAL, "id", ["same_family_score", "cross_family_score"]),
    "same_family/judged_claude.jsonl": (N_REAL, "id", ["same_family", "cross_family"]),
    "rcaeval/checkpoint.jsonl": (N_RCA, "case", []),
    "parser/edge_provenance_checkpoint.jsonl": (N_ALL, "id", []),
    **{f"accuracy/judged_{j}.jsonl": (N_ALL, "id", list(LEAF)) for j in JUDGES},
    **{f"baselines/judged_{j}.jsonl": (N_ALL, "id", ["rag"] + [f"zero_{k}" for k in JUDGES]) for j in JUDGES},
    **{f"baselines/fold_split/judged_{j}.jsonl": (N_FOLD, "id", ["loo_local", "fold"]) for j in JUDGES},
    **{f"positive_control/multi_judge/judged_{j}.jsonl": (N_SYN, "id", PC_FIELDS) for j in JUDGES},
    **{f"cause_masking/control_judged_{j}.jsonl": (N_SYN, "id", ["leaky", "gated", "masked_words", "masked_other"]) for j in JUDGES},
    **{f"repeat_generation/judged_{j}.jsonl": (N_REAL, "id", ["leaky", "gated", "new_1", "new_2", "new_3"]) for j in JUDGES},
    **{f"withheld_cause/judged_{j}.jsonl": (N_REAL, "id", ["gated", "withheld"]) for j in JUDGES},
    **{f"human_evaluation/judged_{j}.jsonl": (N_REAL, "id", ["zero_shot", "baseline", "rag"]) for j in JUDGES},
}


def check_files() -> dict:
    out = {}
    for rel, (n, key, fields) in EXPECTED.items():
        r = rows(rel, key)
        if len(r) != n:
            raise SystemExit(f"{rel}: {len(r)} unique {key}s, the design needs {n}")
        for f in fields:
            empty = [i for i, row in r.items() if row.get(f) is None or row.get(f) == ""]
            if empty:
                raise SystemExit(f"{rel}: {len(empty)} rows without {f} (first: {empty[0]})")
        out[rel] = n
    return out


# ---------------------------------------------------------------- state ---
D: dict = {}            # numbers.json
STATED: dict = {}       # numbers.csv: name -> value as printed
TESTS: list = []        # the significance tests, for Appendix D


def state(name: str, value: str):
    assert re.fullmatch(r"[A-Za-z]+", name), f"a name must be letters only: {name}"
    assert name not in STATED, f"stated twice: {name}"
    assert value != "", name
    STATED[name] = value


def test(family: str, comparison: str, kind: str, n, estimate: str, p: float) -> float:
    TESTS.append({"family": family, "comparison": comparison, "test": kind, "n": n, "estimate": estimate, "p": float(p)})
    return p


def tidy(x):
    if x is None or isinstance(x, (bool, int, str)):
        return x
    if isinstance(x, float):
        return float(f"{x:.6g}")
    if isinstance(x, dict):
        return {str(k): tidy(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [tidy(v) for v in x]
    return tidy(x.item())


def boot_mean_ci(values) -> list:
    v = np.asarray(values, float)
    rng = np.random.default_rng(SEED)
    means = v[rng.integers(0, len(v), size=(BOOT, len(v)))].mean(axis=1)
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


def cluster_ci(values, groups) -> list:
    """95% percentile interval of a mean when whole groups (organizations, documents, injections) are resampled."""
    names, which = np.unique(np.asarray(groups), return_inverse=True)
    total, size = np.bincount(which, weights=np.asarray(values, float)), np.bincount(which)
    draw = np.random.default_rng(SEED).integers(0, len(names), size=(BOOT, len(names)))
    return [float(v) for v in np.percentile(total[draw].sum(axis=1) / size[draw].sum(axis=1), [2.5, 97.5])]


def wilson(k: int, n: int, z: float = 1.96) -> list:
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [c - h, c + h]


# ------------------------------------------------------------- sections ---
def incidents() -> dict:
    out = {}
    for d in sorted(INCIDENTS.glob("incident_*")):
        gt = json.loads((d / "ground_truth.json").read_text())
        cause = gt.get("root_cause", "")
        import check_log_leakage as audit
        meta = json.loads((d / "metadata.json").read_text())
        rec = {"company": str(meta.get("company", "")).strip().lower(), "dated": bool(re.search(r"\d{4}", str(meta.get("date")))), "real": bool(gt.get("logs_available")), "cause_words": len(audit.content_words(cause)), "E_gated": audit.leakage_ratio(cause, (d / "logs.txt").read_text()),
               "self_diagnosing_gated": bool(audit.banned_phrase_hits((d / "logs.txt").read_text()))}
        if (d / "logs_leaky.txt").exists():
            text = (d / "logs_leaky.txt").read_text()
            rec.update(E_leaky=audit.leakage_ratio(cause, text), self_diagnosing_leaky=bool(audit.banned_phrase_hits(text)))
        out[d.name] = rec
    return out


def corpus(inc: dict):
    real = [i for i, r in inc.items() if r["real"]]
    syn = [i for i, r in inc.items() if not r["real"]]
    paired = [i for i in syn if "E_leaky" in inc[i]]
    if (len(inc), len(real), len(syn), len(paired)) != (N_ALL, N_REAL, N_SYN, N_SYN):
        raise SystemExit(f"incidents: {len(inc)} in total, {len(real)} real, {len(syn)} synthetic, {len(paired)} with a leaky log")
    D["corpus"] = {"incidents": N_ALL, "real": N_REAL, "synthetic": N_SYN, "paired": len(paired), "gate": GATE,
                   "fold_incidents": N_FOLD, "rcaeval_cases": N_RCA, "rated_texts": N_RATED}
    for name, v in (("NumIncidents", N_ALL), ("NumReal", N_REAL), ("NumSynthetic", N_SYN), ("NumPaired", N_SYN),
                    ("NumFoldIncidents", N_FOLD), ("NumRcaevalCases", N_RCA), ("NumRatedTexts", N_RATED)):
        state(name, cnt(v))
    state("GateThreshold", format(rnd(GATE, 2), "f"))
    words = [r["cause_words"] for r in inc.values()]
    if min(words) != 1:
        raise SystemExit("incidents: the paper says that every cause has at least one content word")
    state("CorpusCauseWordsMedian", cnt(int(statistics.median(words))))
    return real, syn, paired


def corpus_checks():
    """Repeated outages and weak causes, the main result without them, and the real excerpts against their public pages."""
    c, x = J("corpus_checks/corpus_checks.json"), J("corpus_checks/real_excerpts.json")
    if (c["records"], c["sets"]["all"]["n"], x["incidents"]) != (N_ALL, N_SYN, N_REAL):
        raise SystemExit("corpus_checks: not 250 records, 200 synthetic ones and 50 excerpts")
    D["corpus_checks"] = {**{k: v for k, v in c.items() if k != "groups"}, "real_excerpts": {k: v for k, v in x.items() if k != "by_incident"}}
    for name, key in (("Outages", "distinct_outages"), ("RepeatedOutages", "repeated_outages"), ("RepeatedRecords", "records_of_repeated_outages"),
                      ("SyntheticOutages", "distinct_synthetic_outages"), ("CausesNamingNone", "cause_names_no_cause"),
                      ("CausesCutOff", "cause_stops_inside_a_sentence")):
        state(f"Corpus{name}", cnt(c[key]))
    state("CorpusSameOutageQueries", cnt(len(c["queries_answered_by_the_same_outage"])))
    state("CorpusListed", cnt(c["public_list"]["linked"]))
    state("CorpusCauseQuoted", cnt(c["public_list"]["cause_quoted"]))
    words = {"one_record_per_outage": "OnePerOutage", "cause_names_a_cause": "NamedCause", "no_known_flaw": "NoKnownFlaw",
             "without_completed_pairs": "WithoutCompleted", "first_prompt_only": "FirstPrompt"}
    for key, w in words.items():
        state(f"Check{w}N", cnt(c["sets"][key]["n"]))
        for j in JUDGES:
            state(f"Check{w}{CAP[j]}Ratio", ratio(c["sets"][key][j]["leaky"]["ratio"]))
    flawless = [c["sets"][k][j] for k in ("one_record_per_outage", "cause_names_a_cause", "no_known_flaw") for j in JUDGES]
    for arm, w in (("leaky", "Leaky"), ("same_generator", "SameGenerator")):
        if min(v[arm]["difference_ci95"][0] for v in flawless) <= 0:
            raise SystemExit(f"corpus_checks.json: an interval of {arm} minus gated includes zero, and the paper says that none does")
        state(f"Check{w}RatioMin", ratio(min(v[arm]["ratio"] for v in flawless)))
        state(f"Check{w}RatioMax", ratio(max(v[arm]["ratio"] for v in flawless)))
        state(f"Check{w}DiffMin", sgn(min(v[arm]["difference"] for v in flawless)))
        state(f"Check{w}DiffMax", sgn(max(v[arm]["difference"] for v in flawless)))
        state(f"Check{w}LowestBound", sgn(min(v[arm]["difference_ci95"][0] for v in flawless)))
    state("ExcerptPagesRead", cnt(x["pages_read"]))
    state("ExcerptLinesCompared", cnt(x["lines_compared"]))
    state("ExcerptLinesFound", cnt(x["lines_found"]))
    state("ExcerptLinesDiffering", cnt(x["lines_compared"] - x["lines_found"]))


def benchmark_without_weak_causes():
    v = D["corpus_checks"]["benchmark_mean_where_the_cause_names_a_cause"]
    if v["n"] != N_ALL - D["corpus_checks"]["cause_names_no_cause"]:
        raise SystemExit("corpus_checks.json: the means without the weak causes are not over all other records")
    for j in JUDGES:
        state(f"AccuracyNamedCause{CAP[j]}", num(v[j]))


def leakage(inc: dict, paired: list, real: list):
    import check_log_leakage as audit
    arms = {"leaky": [inc[i]["E_leaky"] for i in paired], "gated": [inc[i]["E_gated"] for i in paired],
            "real": [inc[i]["E_gated"] for i in real]}
    out = {a: {"n": len(v), "mean_E": statistics.mean(v), "median_E": statistics.median(v), "max_E": max(v),
               "n_at_or_above_gate": sum(x >= GATE for x in v)} for a, v in arms.items()}
    out["leaky"]["n_E_at_least_high"] = sum(x >= audit.HIGH_THRESHOLD for x in arms["leaky"])
    out["leaky"]["n_self_diagnosing"] = sum(inc[i]["self_diagnosing_leaky"] for i in paired)
    out["gated"]["n_self_diagnosing"] = sum(inc[i]["self_diagnosing_gated"] for i in paired)
    p = float(mannwhitneyu(arms["real"], arms["gated"], alternative="two-sided").pvalue)
    out["real_vs_gated_mannwhitney_p"] = test("Evidence explicitness", "E of real logs against gated logs", "Mann-Whitney U",
                                              f"{len(arms['real'])} vs {len(arms['gated'])}",
                                              f"means {num(statistics.mean(arms['real']))} and {num(statistics.mean(arms['gated']))}", p)
    D["leakage_audit"] = out
    D["series"] = {"E": {"ids": paired, **{a: arms[a] for a in ("leaky", "gated")}, "real_ids": real, "real": arms["real"]}}
    for a, w in (("leaky", "Leaky"), ("gated", "Gated"), ("real", "Real")):
        state(f"E{w}Mean", num(out[a]["mean_E"]))
        state(f"E{w}Median", num(out[a]["median_E"]))
        state(f"E{w}Max", num(out[a]["max_E"]))
        state(f"E{w}AboveGate", cnt(out[a]["n_at_or_above_gate"]))
    state("ELeakyAtLeastHigh", cnt(out["leaky"]["n_E_at_least_high"]))
    state("EGatedAtZero", cnt(sum(x == 0 for x in arms["gated"])))
    state("ELeakySelfDiagnosing", cnt(out["leaky"]["n_self_diagnosing"]))
    state("EGatedSelfDiagnosing", cnt(out["gated"]["n_self_diagnosing"]))
    state("ERealVsGatedP", pval(p))
    state("ERatioLeakyToGated", ratio(out["leaky"]["mean_E"] / out["gated"]["mean_E"]))


def dose_response(inc: dict, paired: list):
    stored = J("positive_control/dose_response.json")["by_judge"]
    out = {"by_judge": {}}
    series = {"ids": paired, "E": [inc[i]["E_leaky"] for i in paired], "E_gated": [inc[i]["E_gated"] for i in paired]}
    for j in JUDGES:
        r = rows(f"positive_control/multi_judge/judged_{j}.jsonl")
        leaky, gated = [r[i]["leaky"] for i in paired], [r[i]["gated"] for i in paired]
        series[j] = leaky
        series[f"{j}_gated"] = gated
        rho, p = spearmanr(series["E"], leaky)
        rho_g, p_g = spearmanr(series["E_gated"], gated)
        if abs(rho - stored[j]["spearman_rho"]) > 6e-4:
            raise SystemExit(f"dose response of {j}: {rho:.4f} here, {stored[j]['spearman_rho']} in dose_response.json: run compute_dose_response.py")
        out["by_judge"][j] = {"n": len(paired), "leaky_rho": float(rho), "leaky_p": float(p), "gated_rho": float(rho_g), "gated_p": float(p_g)}
        test("Dose response", f"E of the leaky logs against the score on them, {JUDGE_LABEL[j]}", "Spearman", len(paired),
             f"rho = {num(rho)}", p)
        test("Dose response", f"E of the gated logs against the score on them, {JUDGE_LABEL[j]}", "Spearman", len(paired),
             f"rho = {num(rho_g)}", p_g)
        state(f"Dose{CAP[j]}Rho", num(rho))
        state(f"Dose{CAP[j]}P", pval(p))
        state(f"DoseGated{CAP[j]}Rho", num(rho_g))
        state(f"DoseGated{CAP[j]}P", pval(p_g))
    emb = J("positive_control/embedding_separation.json")["summary"]
    out["embedding_separation"] = {"model": J("positive_control/embedding_separation.json")["metadata"]["model"], "n": emb["n"],
                                   "leaky": emb["leaky_separation"], "gated": emb["gated_separation"],
                                   "reduction": emb["leaky_separation"] / emb["gated_separation"]}
    state("EmbeddingSeparationLeaky", num(emb["leaky_separation"]))
    state("EmbeddingSeparationGated", num(emb["gated_separation"]))
    state("EmbeddingSeparationReduction", ratio(out["embedding_separation"]["reduction"]))
    D["dose_response"] = out
    D["series"]["dose"] = series


def inflation(paired: list):
    s = J("positive_control/inflation_summary.json")
    if s["boot_n"] != BOOT or s["seed"] != SEED:
        raise SystemExit("inflation_summary.json was made with other bootstrap settings")
    out = {"judge": s["judge"], "readers": {}, "pipeline_by_judge": {}, "readers_by_judge": {}}

    def entry(r):
        return {"n": r["n"], "leaky": r["leaky_mean"], "gated": r["gated_mean"], "ratio": r["inflation_ratio"],
                "ratio_ci95_bca": r["ci95_bca"], "ratio_ci95_percentile": r["ci95_percentile"],
                "difference": r["inflation_difference"], "difference_ci95": r["ci95_difference_percentile"],
                "difference_ci95_bca": r["ci95_difference_bca"]}

    for key, (word, label, _) in READERS.items():
        out["readers"][word] = entry(s["readers"][key])
    for j in JUDGES:
        out["pipeline_by_judge"][j] = entry(s["pipeline_by_judge"][j])
        out["readers_by_judge"][j] = {READERS[k][0]: entry(v) for k, v in s["readers_by_judge"][j].items()}
    for r in list(out["readers"].values()) + list(out["pipeline_by_judge"].values()):
        if r["n"] != N_SYN:
            raise SystemExit("inflation_summary.json: a reader is not on 200 pairs")

    def state_all(prefix, e):
        state(prefix + "Leaky", num(e["leaky"]))
        state(prefix + "Gated", num(e["gated"]))
        state(prefix + "Ratio", ratio(e["ratio"]))
        state(prefix + "RatioCi", interval(*e["ratio_ci95_bca"], ratio_fmt=True))
        state(prefix + "Diff", sgn(e["difference"]))
        state(prefix + "DiffCi", interval(*e["difference_ci95"]))

    for j in JUDGES:
        state_all(f"Inflation{CAP[j]}", out["pipeline_by_judge"][j])
    for word, e in out["readers"].items():
        state_all(f"Reader{word}", e)
    pj = out["pipeline_by_judge"]
    state("InflationRatioMin", ratio(min(e["ratio"] for e in pj.values())))
    state("InflationRatioMax", ratio(max(e["ratio"] for e in pj.values())))
    state("InflationDiffMin", sgn(min(e["difference"] for e in pj.values())))
    state("InflationDiffMax", sgn(max(e["difference"] for e in pj.values())))
    state("InflationRatioSpread", num(max(e["ratio"] for e in pj.values()) / min(e["ratio"] for e in pj.values()), 1))
    state("InflationDiffSpread", num(max(e["difference"] for e in pj.values()) / min(e["difference"] for e in pj.values()), 1))
    rd = [out["readers"][w] for w in ("Random", "Content", "Severity")]
    state("ReadersLineRatioMin", ratio(min(e["ratio"] for e in rd)))
    state("ReadersLineRatioMax", ratio(max(e["ratio"] for e in rd)))
    state("ReadersLineDiffMin", sgn(min(e["difference"] for e in rd)))
    state("ReadersLineDiffMax", sgn(max(e["difference"] for e in rd)))
    state("ReadersLineGatedMax", num(max(e["gated"] for e in rd)))
    lowest = min(e["difference_ci95"][0] for by in out["readers_by_judge"].values() for e in by.values())
    if lowest <= 0 or any(len(by) != len(READERS) for by in out["readers_by_judge"].values()):
        raise SystemExit("inflation_summary.json: the paper says that all six readers gain under all three judges")
    state("ReadersAllJudgesLowestBound", sgn(lowest))
    for j in JUDGES:
        e = out["readers_by_judge"][j]["Random"]
        state(f"ReaderRandom{CAP[j]}Ratio", ratio(e["ratio"]))
        state(f"ReaderRandom{CAP[j]}Diff", sgn(e["difference"]))
    # the means of every reader with a bootstrap interval, for the six-reader figure
    r = rows("positive_control/multi_judge/judged_claude.jsonl")
    ci = {}
    for key, (word, _, stem) in READERS.items():
        ci[word] = {a: {"mean": statistics.mean(r[i][f"{stem}{a}"] for i in paired),
                        "ci95": boot_mean_ci([r[i][f"{stem}{a}"] for i in paired])} for a in ("leaky", "gated")}
        if abs(ci[word]["leaky"]["mean"] - out["readers"][word]["leaky"]) > 6e-4:
            raise SystemExit(f"reader {word}: the judged file and inflation_summary.json disagree: run analyze_inflation.py")
    out["reader_means_ci95_claude"] = ci
    D["inflation"] = out


def test_retest(paired: list):
    out = {}
    for j in JUDGES:
        a, b = rows(f"accuracy/judged_{j}.jsonl"), rows(f"positive_control/multi_judge/judged_{j}.jsonl")
        d = [b[i]["gated"] - a[i]["narrative"] for i in paired]
        out[j] = {"n": len(d), "share_differing": sum(x != 0 for x in d) / len(d), "mean_abs_difference": statistics.mean(abs(x) for x in d),
                  "mean_change": statistics.mean(d)}
        state(f"Retest{CAP[j]}Share", pct(out[j]["share_differing"]))
        state(f"Retest{CAP[j]}Abs", num(out[j]["mean_abs_difference"]))
        state(f"Retest{CAP[j]}Change", sgn(out[j]["mean_change"]))
        out[j]["mean_abs_difference_where_it_differs"] = statistics.mean(abs(x) for x in d if x)
        state(f"Retest{CAP[j]}AbsWhereDifferent", num(out[j]["mean_abs_difference_where_it_differs"], 2))
    D["judge_test_retest"] = out


def same_generator(paired: list):
    s = J("same_generator/same_generator.json")
    out = {"n": s["n_generated"], "generator": s["generator"], "mean_E": s["E"], "by_judge": {}}
    if s["n_generated"] != N_SYN or s["format_gate_pass"] != N_SYN:
        raise SystemExit("same_generator.json: not 200 logs that all pass the format gate")
    state("SameGeneratorE", num(s["E"]["same_generator"]))
    state("SameGeneratorGatedE", num(s["E"]["gated"]))
    state("SameGeneratorLogsPassing", cnt(s["format_gate_pass"]))
    for j in JUDGES:
        p = s["by_judge"][j]["pipeline"]
        r = rows(f"positive_control/multi_judge/judged_{j}.jsonl")
        leaky, same = [r[i]["leaky"] for i in paired], [r[i]["same_generator"] for i in paired]
        pw = float(wilcoxon(np.round(np.subtract(leaky, same), 6)).pvalue)      # rounded, so that equal differences tie
        out["by_judge"][j] = {**p, "leaky_minus_same_generator": statistics.mean(a - b for a, b in zip(leaky, same)),
                              "leaky_minus_same_generator_wilcoxon_p": pw, "random_line": s["by_judge"][j]["random_line"]}
        test("Leaky against same generator", f"leaky against same-generator logs, {JUDGE_LABEL[j]}", "Wilcoxon signed-rank", N_SYN,
             f"difference {sgn(out['by_judge'][j]['leaky_minus_same_generator'])}", pw)
        state(f"SameGenerator{CAP[j]}Mean", num(p["same_generator_mean"]))
        state(f"SameGenerator{CAP[j]}Ratio", ratio(p["ratio"]))
        state(f"SameGenerator{CAP[j]}RatioCi", interval(*p["ratio_ci95"], ratio_fmt=True))
        state(f"SameGenerator{CAP[j]}Diff", sgn(p["difference"]))
        state(f"SameGenerator{CAP[j]}DiffCi", interval(*p["difference_ci95"]))
        state(f"LeakyOverSameGenerator{CAP[j]}", sgn(out["by_judge"][j]["leaky_minus_same_generator"]))
        state(f"LeakyOverSameGenerator{CAP[j]}P", pval(pw))
        state(f"SameGenerator{CAP[j]}Share", pct(p["difference"] / D["inflation"]["pipeline_by_judge"][j]["difference"], 0))
        line = s["by_judge"][j]["random_line"]
        state(f"SameGeneratorRandom{CAP[j]}Diff", sgn(line["difference"]))
        state(f"SameGeneratorRandom{CAP[j]}DiffCi", interval(*line["difference_ci95"]))
    per_judge = [s["by_judge"][j]["pipeline"] for j in JUDGES]
    state("SameGeneratorDiffMin", sgn(min(p["difference"] for p in per_judge)))
    state("SameGeneratorDiffMax", sgn(max(p["difference"] for p in per_judge)))
    state("SameGeneratorRatioMin", ratio(min(p["ratio"] for p in per_judge)))
    state("SameGeneratorRatioMax", ratio(max(p["ratio"] for p in per_judge)))
    D["same_generator"] = out


def passing_same_generator(paired: list):
    """The same-generator logs that would pass the leakage check, although their writer was not told to hide the cause."""
    import check_log_leakage as audit
    pred = rows("same_generator/predictions.jsonl")
    text = {i: need(f"same_generator/logs/{i}.txt").read_text() for i in paired}
    E = {i: audit.leakage_ratio(pred[i]["root_cause"], text[i]) for i in paired}
    if abs(statistics.mean(E.values()) - D["same_generator"]["mean_E"]["same_generator"]) > 6e-5:
        raise SystemExit("same_generator: E of the stored logs differs from same_generator.json")
    ok = [i for i in paired if E[i] <= GATE and not audit.banned_phrase_hits(text[i])]
    groups = {"Zero": [i for i in ok if E[i] == 0], "Upper": [i for i in ok if E[i] >= 0.20]}
    out = {"n": len(ok), "mean_E": statistics.mean(E[i] for i in ok), "n_by_group": {g: len(v) for g, v in groups.items()}, "by_judge": {}}
    state("PassingN", cnt(len(ok)))
    for g, v in groups.items():
        state(f"Passing{g}N", cnt(len(v)))
    for j in JUDGES:
        r = rows(f"positive_control/multi_judge/judged_{j}.jsonl")
        d = {i: r[i]["same_generator"] - r[i]["gated"] for i in ok}
        out["by_judge"][j] = {"difference": statistics.mean(d.values()), "difference_ci95": boot_mean_ci([d[i] for i in ok]),
                              **{g: statistics.mean(d[i] for i in v) for g, v in groups.items()}}
        state(f"Passing{CAP[j]}Diff", sgn(out["by_judge"][j]["difference"]))
        state(f"Passing{CAP[j]}DiffCi", interval(*out["by_judge"][j]["difference_ci95"]))
    for g in groups:
        state(f"Passing{g}DiffMin", sgn(min(v[g] for v in out["by_judge"].values())))
        state(f"Passing{g}DiffMax", sgn(max(v[g] for v in out["by_judge"].values())))
    D["same_generator"]["passing_the_leakage_check"] = out


def short_acronyms(paired: list):
    """Upper-case tokens of two or three characters, which E does not see."""
    short = lambda s: set(re.findall(r"\b[A-Z][A-Z0-9]{1,2}\b", s))
    found = {}
    for i in paired:
        cause = short(json.loads((INCIDENTS / i / "ground_truth.json").read_text())["root_cause"])
        if cause:
            found[i] = sorted(cause & short((INCIDENTS / i / "logs.txt").read_text()))
    D["short_acronyms"] = {"n_causes": len(found), "in_gated_logs": {i: v for i, v in found.items() if v}}
    state("AcronymCauses", cnt(len(found)))
    state("AcronymGatedLogs", cnt(sum(bool(v) for v in found.values())))


def cause_masking():
    s = J("cause_masking/cause_masking.json")
    m = s["masking"]
    if s["n_incidents"] != N_SYN or m["E_masked_words_max"] != 0 or m["E_masked_lines_max"] != 0:
        raise SystemExit("cause_masking.json: not 200 incidents with E equal to 0 in both masked sets")
    kinds = {"words": "MaskedWords", "lines": "MaskedLines"}
    readers = {"pipeline": "Pipeline", "random line": "Random", "top-content line": "Content", "highest-severity line": "Severity"}
    D["cause_masking"] = s
    state("MaskedWordsReplacedMean", num(m["words"]["replacements_mean"], 1))
    state("MaskedWordsLevelIncidents", cnt(m["words"]["incidents_with_a_level_word_masked"]))
    state("MaskedLinesRemovedMean", num(m["lines"]["removed_mean"], 1))
    state("MaskedLinesLeftMean", num(m["lines"]["lines_left_mean"], 1))
    state("MaskedLinesFewerThanFive", cnt(m["lines"]["incidents_with_fewer_than_5_lines"]))
    state("MaskedLinesNoneLeft", cnt(m["lines"]["incidents_with_no_line_left"]))
    for k, K in kinds.items():
        f = s["failed"][k]
        state(f"{K}PipelineFailed", cnt(f["no_prediction_stored"] + f["empty_narrative"]))
        for label, R in readers.items():
            c = s["readers"][label][k]
            state(f"{K}{R}Mean", num(c["masked_mean"]))
            state(f"{K}{R}LeakyMinusMasked", sgn(c["leaky_minus_masked"]))
            state(f"{K}{R}LeakyMinusMaskedCi", interval(*c["leaky_minus_masked_ci95"]))
            state(f"{K}{R}MaskedMinusGated", sgn(c["masked_minus_gated"]))
            state(f"{K}{R}MaskedMinusGatedCi", interval(*c["masked_minus_gated_ci95"]))
            state(f"{K}{R}ShareRemoved", pct(c["share_of_gap_removed"]))
            state(f"{K}{R}ShareRemovedCi", f"[{pct(c['share_of_gap_removed_ci95'][0])}, {pct(c['share_of_gap_removed_ci95'][1])}]")
            state(f"{K}{R}Spearman", num(c["spearman_E_masked_score"]["rho"]))
    for label, R in readers.items():
        state(f"CauseMasking{R}LeakyMean", num(s["readers"][label]["words"]["leaky_mean"]))
        state(f"CauseMasking{R}GatedMean", num(s["readers"][label]["words"]["gated_mean"]))
    deleted_lines_split()


def deleted_lines_split():
    """The pipeline on the line-deleted logs, split by how many lines are left (a split chosen after the run)."""
    left = {i: r["lines_left"] for i, r in rows("cause_masking/logs_masked_lines.jsonl").items()}
    masked = rows("cause_masking/judged_claude.jsonl")
    both = rows("positive_control/multi_judge/judged_claude.jsonl")
    groups = {"Empty": [i for i in left if left[i] == 0], "NonEmpty": [i for i in left if left[i] > 0],
              "Long": [i for i in left if left[i] >= 9]}
    if len(left) != N_SYN or sum(len(groups[g]) for g in ("Empty", "NonEmpty")) != N_SYN:
        raise SystemExit("logs_masked_lines.jsonl: not 200 incidents")
    out = {"long_means_at_least": 9}
    for g, ids in groups.items():
        a = np.array([[masked[i]["pipeline_masked_lines"], both[i]["gated"], both[i]["leaky"]] for i in sorted(ids)], float)
        m = a[np.random.default_rng(SEED).integers(0, len(a), (BOOT, len(a)))].mean(axis=1)
        diff_ci = np.percentile(m[:, 0] - m[:, 1], [2.5, 97.5]).tolist()
        share_ci = np.percentile((m[:, 2] - m[:, 0]) / (m[:, 2] - m[:, 1]), [2.5, 97.5]).tolist()
        mean = a.mean(axis=0).tolist()
        out[g] = {"n": len(a), "masked_mean": mean[0], "gated_mean": mean[1], "leaky_mean": mean[2],
                  "masked_minus_gated": mean[0] - mean[1], "masked_minus_gated_ci95": diff_ci,
                  "share_of_gap_removed": (mean[2] - mean[0]) / (mean[2] - mean[1]), "share_of_gap_removed_ci95": share_ci}
        state(f"MaskedLines{g}N", cnt(len(a)))
        state(f"MaskedLines{g}Mean", num(mean[0]))
        state(f"MaskedLines{g}Gated", num(mean[1]))
        state(f"MaskedLines{g}MaskedMinusGated", sgn(mean[0] - mean[1]))
        state(f"MaskedLines{g}MaskedMinusGatedCi", interval(*diff_ci))
        state(f"MaskedLines{g}ShareRemoved", pct(out[g]["share_of_gap_removed"]))
        state(f"MaskedLines{g}ShareRemovedCi", f"[{pct(share_ci[0])}, {pct(share_ci[1])}]")
    D["deleted_lines_split"] = out


def masking_control():
    """Other words masked instead of the cause's: is the drop the answer, or any damage to the log?"""
    s, logs = J("cause_masking/masking_control.json")["by_judge"], J("cause_masking/masking_control_logs.json")
    if set(s) != set(JUDGES) or any(s[j]["n"] != N_SYN for j in JUDGES):
        raise SystemExit("masking_control.json: not three judges on 200 incidents")
    if {s[j]["reading"] for j in JUDGES} != {"mostly the cause's words"}:
        raise SystemExit("masking_control.json: the paper says that under every judge most of the drop comes from the cause's words")
    D["masking_control"] = {"logs": logs, "by_judge": s}
    state("MaskedOtherReplacedMean", num(logs["replaced_per_log_here"], 1))
    state("MaskedOtherEqualCount", cnt(logs["logs_with_equal_count"]))
    for j in JUDGES:
        v, c = s[j], CAP[j]
        for key, w in (("share_of_gap_removed_cause_words", "MaskedCause"), ("share_of_gap_removed_other_words", "MaskedOther")):
            state(f"{w}{c}Share", pct(v[key]["mean"]))
            state(f"{w}{c}ShareCi", f"[{pct(v[key]['ci95'][0])}, {pct(v[key]['ci95'][1])}]")
        for arm, w in (("leaky", "Leaky"), ("gated", "Gated"), ("masked_words", "Cause"), ("masked_other", "Other")):
            state(f"MaskingControl{c}{w}", num(v["means"][arm]))
        d = v["primary_other_minus_cause_masked"]
        state(f"MaskingControl{c}Diff", sgn(d["mean"]))
        state(f"MaskingControl{c}DiffCi", interval(*d["ci95"]))
        test("Cause masking", f"other words masked against the cause's words masked, {JUDGE_LABEL[j]}", "Wilcoxon signed-rank", N_SYN,
             f"difference {sgn(d['mean'])}", d["wilcoxon_p"])
    for key, w in (("share_of_gap_removed_cause_words", "MaskedCause"), ("share_of_gap_removed_other_words", "MaskedOther")):
        shares = [s[j][key]["mean"] for j in JUDGES]
        state(f"{w}ShareMin", pct(min(shares)))
        state(f"{w}ShareMax", pct(max(shares)))
        laptop = [s[j]["same_machine_only"][key]["mean"] for j in JUDGES]  # the plan asks for these incidents on their own
        state(f"{w}LaptopShareMin", pct(min(laptop)))
        state(f"{w}LaptopShareMax", pct(max(laptop)))
    state("MaskingControlLargestP", pval(max(s[j]["primary_other_minus_cause_masked"]["wilcoxon_p"] for j in JUDGES)))
    shares = ("share_of_gap_removed_cause_words", "share_of_gap_removed_other_words")
    shift = math.ceil(max(100 * abs(s[j]["no_level_word_masked"][k]["mean"] - s[j][k]["mean"]) for j in JUDGES for k in shares))
    state("MaskedLevelShift", f"{cnt(shift)} percentage point{'s' if shift != 1 else ''}")
    if {s[j]["no_level_word_masked"]["n"] for j in JUDGES} != {N_SYN - 4}:
        raise SystemExit("masking_control.json: the paper says that a level word was masked in four logs")
    if {s[j]["same_machine_only"]["n"] for j in JUDGES} != {51}:
        raise SystemExit("masking_control.json: the paper says that 51 incidents were run on the laptop")
    # the 183 logs in which both versions mask the same number of words
    marks = {k: {i: r["logs"].count("[redacted]") for i, r in rows(f"cause_masking/logs_masked_{k}.jsonl").items()} for k in ("words", "other")}
    equal = [i for i in marks["words"] if marks["words"][i] == marks["other"][i]]
    if len(equal) != logs["logs_with_equal_count"]:
        raise SystemExit("masking_control_logs.json: another number of logs with equal counts than the stored logs show")
    D["masking_control"]["equal_count_only"] = kept = {"n": len(equal), "cause_words": {}, "other_words": {}}
    for j in JUDGES:
        r = rows(f"cause_masking/control_judged_{j}.jsonl")
        m = {a: statistics.mean(r[i][a] for i in equal) for a in ("leaky", "gated", "masked_words", "masked_other")}
        kept["cause_words"][j] = (m["leaky"] - m["masked_words"]) / (m["leaky"] - m["gated"])
        kept["other_words"][j] = (m["leaky"] - m["masked_other"]) / (m["leaky"] - m["gated"])
        if kept["other_words"][j] >= kept["cause_words"][j] / 2:
            raise SystemExit("masking control: with equal counts the other words remove half as much as the cause's words, and the paper says that they hardly remove any")
    for k, w in (("cause_words", "MaskedCause"), ("other_words", "MaskedOther")):
        state(f"{w}EqualShareMin", pct(min(kept[k].values())))
        state(f"{w}EqualShareMax", pct(max(kept[k].values())))
    state("MaskedOtherShareHighestBound", pct(max(s[j]["share_of_gap_removed_other_words"]["ci95"][1] for j in JUDGES), 0))


def repeat_generation():
    """Three new draws of the leaky logs of 50 incidents."""
    s = J("repeat_generation/repeat_generation.json")["by_judge"]
    if set(s) != set(JUDGES) or any(s[j]["n"] != N_REAL for j in JUDGES):
        raise SystemExit("repeat_generation.json: not three judges on 50 incidents")
    D["repeat_generation"] = s
    new = ("new_1", "new_2", "new_3")
    for j in JUDGES:
        v, c = s[j]["draws"], CAP[j]
        state(f"Redraw{c}Stored", sgn(v["leaky"]["gap"]))
        state(f"Redraw{c}StoredCi", interval(*v["leaky"]["gap_ci95"]))
        state(f"Redraw{c}Min", sgn(min(v[d]["gap"] for d in new)))
        state(f"Redraw{c}Max", sgn(max(v[d]["gap"] for d in new)))
        state(f"Redraw{c}LowestBound", sgn(min(v[d]["gap_ci95"][0] for d in new)))
        state(f"Redraw{c}RatioMin", ratio(min(v[d]["ratio"] for d in new)))
        state(f"Redraw{c}RatioMax", ratio(max(v[d]["ratio"] for d in new)))
        state(f"Redraw{c}Reading", s[j]["reading"])
    if min(s[j]["draws"][d]["gap_ci95"][0] for j in JUDGES for d in new) <= 0:
        raise SystemExit("repeat_generation.json: a new draw has a gap whose interval includes zero, and the paper says that none does")
    if {s[j]["reading"] for j in JUDGES} != {"does not depend on one draw"}:
        raise SystemExit("repeat_generation.json: the paper says that under every judge the result does not depend on one draw")
    every = [s[j]["draws"][d] for j in JUDGES for d in new]
    state("RedrawDiffMin", sgn(min(v["gap"] for v in every)))
    state("RedrawDiffMax", sgn(max(v["gap"] for v in every)))
    state("RedrawLowestBound", sgn(min(v["gap_ci95"][0] for v in every)))
    state("RedrawRatioMin", ratio(min(v["ratio"] for v in every)))
    state("RedrawRatioMax", ratio(max(v["ratio"] for v in every)))
    state("RedrawSeMax", num(max(s[j]["se_of_a_mean_over_200_from_the_draw"] for j in JUDGES)))
    E = [s["claude"]["draws"][d]["E"] for d in new]
    state("RedrawEMin", num(min(E)))
    state("RedrawEMax", num(max(E)))
    state("RedrawEStored", num(s["claude"]["draws"]["leaky"]["E"]))


def meaning_check():
    """A model asked whether a log states its cause in other words; not sensitive enough, so only the shares are reported."""
    s = J("meaning_check/meaning_check.json")
    if s["n_calls"] != 850 or s["sensitive_enough"]:
        raise SystemExit("meaning_check.json: not 850 calls, or the check is sensitive enough and the paper says that it is not")
    D["meaning_check"] = {"n_calls": s["n_calls"], "arms": s["arms"], "sensitive_enough": s["sensitive_enough"]}
    state("MeaningCalls", cnt(s["n_calls"]))
    kept = s["gap_without_gated_yes_or_partly"]
    if min(v["gap"]["ci95"][0] for v in kept["judges"].values()) <= 0:
        raise SystemExit("meaning_check.json: without the flagged gated logs a gap includes zero, and the paper says that the gap stays")
    D["meaning_check"]["gap_without_flagged_gated_logs"] = kept
    state("MeaningFlaggedGated", cnt(N_SYN - kept["n_kept"]))
    state("MeaningGapKeptMin", sgn(min(v["gap"]["mean"] for v in kept["judges"].values())))
    state("MeaningGapKeptMax", sgn(max(v["gap"]["mean"] for v in kept["judges"].values())))
    for arm, w in (("leaky", "Leaky"), ("same_generator", "SameGenerator"), ("gated", "Gated"), ("real", "Real"), ("other_cause", "OtherCause")):
        a = s["arms"][arm]
        state(f"Meaning{w}Yes", pct(a["yes"]["mean"], 1))
        state(f"Meaning{w}Any", pct(a["yes_or_partly"]["mean"], 1))
        for k, K in (("yes", "Yes"), ("yes_or_partly", "Any")):
            state(f"Meaning{w}{K}Ci", f"[{pct(a[k]['ci95'][0])}, {pct(a[k]['ci95'][1])}]")


def withheld_and_family():
    s = J("withheld_cause/withheld_cause.json")
    if s["n_sampled"] != N_REAL or s["gate_pass"] != N_REAL:
        raise SystemExit("withheld_cause.json: not 50 incidents that all pass the gate")
    out = {"n": s["n_sampled"], "n_passing_gate": s["gate_pass"], "generator": s["generator"], "E": s["E"], "by_judge": {}}
    state("WithheldE", num(s["E"]["withheld"]))
    state("WithheldGatedE", num(s["E"]["gated"]))
    state("WithheldPassing", cnt(s["gate_pass"]))
    for j in JUDGES:
        v = s["by_judge"][j]
        out["by_judge"][j] = {k: v[k] for k in ("n", "gated_mean", "withheld_mean", "mean_delta_gated_minus_withheld", "wilcoxon_p")}
        out["by_judge"][j].update(header_only_delta=v["header_only"]["mean_delta"], header_only_n=v["header_only"]["n"],
                                  with_symptoms_delta=v["with_symptoms"]["mean_delta"], with_symptoms_n=v["with_symptoms"]["n"])
        test("Withheld cause", f"gated against withheld-cause logs, {JUDGE_LABEL[j]}", "Wilcoxon signed-rank", v["n"],
             f"difference {sgn(v['mean_delta_gated_minus_withheld'])}", v["wilcoxon_p"])
        state(f"Withheld{CAP[j]}Gated", num(v["gated_mean"]))
        state(f"Withheld{CAP[j]}Withheld", num(v["withheld_mean"]))
        state(f"Withheld{CAP[j]}Diff", sgn(v["mean_delta_gated_minus_withheld"]))
        state(f"Withheld{CAP[j]}P", pval(v["wilcoxon_p"]))
        state(f"Withheld{CAP[j]}Share", pct(v["mean_delta_gated_minus_withheld"] / v["gated_mean"], 0))
        state(f"Withheld{CAP[j]}HeaderOnlyDiff", sgn(v["header_only"]["mean_delta"]))
        state(f"Withheld{CAP[j]}SymptomsDiff", sgn(v["with_symptoms"]["mean_delta"]))
    d = [out["by_judge"][j]["mean_delta_gated_minus_withheld"] for j in JUDGES]
    held = {j: rows(f"withheld_cause/judged_{j}.jsonl") for j in JUDGES}
    for j in JUDGES:
        delta = [r["gated"] - r["withheld"] for r in held[j].values()]
        ci = boot_mean_ci(delta)
        if abs(statistics.mean(delta) - out["by_judge"][j]["mean_delta_gated_minus_withheld"]) > 6e-5:
            raise SystemExit(f"withheld_cause: judged_{j}.jsonl and withheld_cause.json disagree")
        out["by_judge"][j]["difference_ci95"] = ci
        state(f"Withheld{CAP[j]}DiffCi", interval(*ci))
        state(f"Withheld{CAP[j]}DiffUpper", num(ci[1], 2))
    state("WithheldDiffMin", num(min(d)))
    state("WithheldDiffMax", num(max(d)))
    state("WithheldHeaderOnly", cnt(out["by_judge"]["claude"]["header_only_n"]))
    state("WithheldWithSymptoms", cnt(out["by_judge"]["claude"]["with_symptoms_n"]))
    D["withheld_cause"] = out
    f = J("same_family/cross_family.json")
    if f["n"] != N_REAL or f["gate_passing"]["n"] > N_REAL:
        raise SystemExit("cross_family.json: not 50 incidents")
    D["same_family"] = {k: f[k] for k in ("n", "same_family_mean", "cross_family_mean", "mean_delta", "wilcoxon_p", "generator_same",
                                           "generator_cross", "gate_passing")}
    D["same_family"]["n_failing_gate"] = f["n"] - f["gate_passing"]["n"]
    test("Same family", "same-family against cross-family logs, all incidents", "Wilcoxon signed-rank", f["n"],
         f"difference {sgn(f['mean_delta'])}", f["wilcoxon_p"])
    test("Same family", "same-family against cross-family logs, gate-passing incidents", "Wilcoxon signed-rank", f["gate_passing"]["n"],
         f"difference {sgn(f['gate_passing']['mean_delta'])}", f["gate_passing"]["wilcoxon_p"])
    state("SameFamilyN", cnt(f["n"]))
    state("SameFamilySame", num(f["same_family_mean"]))
    state("SameFamilyCross", num(f["cross_family_mean"]))
    state("SameFamilyDiff", sgn(f["mean_delta"]))
    family = rows("same_family/judged_claude.jsonl")
    ci = boot_mean_ci([r["same_family"] - r["cross_family"] for r in family.values()])
    D["same_family"]["mean_delta_ci95"] = ci
    state("SameFamilyDiffCi", interval(*ci))
    state("SameFamilyP", pval(f["wilcoxon_p"]))
    state("SameFamilyFailingGate", cnt(D["same_family"]["n_failing_gate"]))
    state("SameFamilyPassingDiff", sgn(f["gate_passing"]["mean_delta"]))
    state("SameFamilyPassingP", pval(f["gate_passing"]["wilcoxon_p"]))
    gate = rows("same_family/checkpoint.jsonl")
    passing = [r["same_family"] - r["cross_family"] for i, r in family.items() if gate[i]["gate_passed"]]
    if len(passing) != f["gate_passing"]["n"] or abs(statistics.mean(passing) - f["gate_passing"]["mean_delta"]) > 6e-5:
        raise SystemExit("same_family: judged_claude.jsonl and cross_family.json disagree on the logs that passed the gate")
    state("SameFamilyPassingDiffCi", interval(*boot_mean_ci(passing)))


def accuracy():
    ar = importlib_import("analyze_results")
    rep = J("accuracy/analysis_report.json")
    es = J("accuracy/e_strata.json")
    pt = J("accuracy/provider_tier.json")
    gv = J("accuracy/generation_variance.json")
    out = {"by_judge": {}, "inter_judge": {}, "e_strata": {}, "provider_tier": {"top5": sorted(pt["top5"])}}
    if es["n_incidents"] != N_ALL:
        raise SystemExit("e_strata.json: not 250 incidents")
    for j in JUDGES:
        p = rep["pipeline"][j]
        if p["n_scored"] != N_ALL:
            raise SystemExit(f"analysis_report.json: {j} scored {p['n_scored']} of 250")
        out["by_judge"][j] = {"n": p["n_scored"], "mean": p["mean"], "mean_ci95": p["mean_ci95"], "acc_at_0.7": p["acc@0.7"],
                              "acc_at_0.5": p["acc@0.5"], "real_mean": p["strata"]["real_logs"]["mean"],
                              "synthetic_mean": p["strata"]["synthetic_logs"]["mean"],
                              "real_vs_synthetic_mannwhitney_p": p["strata"]["real_vs_synth_mannwhitney_p"]}
        test("Benchmark scores", f"real against synthetic stratum, {JUDGE_LABEL[j]}", "Mann-Whitney U", N_ALL,
             f"means {num(p['strata']['real_logs']['mean'])} and {num(p['strata']['synthetic_logs']['mean'])}",
             p["strata"]["real_vs_synth_mannwhitney_p"])
        c = CAP[j]
        state(f"Accuracy{c}Mean", num(p["mean"]))
        state(f"Accuracy{c}MeanCi", interval(*p["mean_ci95"]))
        state(f"Accuracy{c}AtHalf", pct(p["acc@0.5"]))
        state(f"Accuracy{c}AtSeven", pct(p["acc@0.7"]))
        state(f"Accuracy{c}Real", num(p["strata"]["real_logs"]["mean"]))
        state(f"Accuracy{c}Synthetic", num(p["strata"]["synthetic_logs"]["mean"]))
        state(f"Accuracy{c}RealP", pval(p["strata"]["real_vs_synth_mannwhitney_p"]))
    means = [out["by_judge"][j]["mean"] for j in JUDGES]
    state("AccuracyMeanMin", num(min(means)))
    state("AccuracyMeanMax", num(max(means)))
    for k, v in rep["pipeline"]["inter_judge"].items():
        a, b = k.split("-")
        out["inter_judge"][k] = v
        test("Benchmark scores", f"per-incident scores of {JUDGE_LABEL[a]} and {JUDGE_LABEL[b]}", "Spearman", v["n"], f"rho = {num(v['rho'])}", v["p"])
        state(f"Agreement{CAP[a]}{CAP[b]}", num(v["rho"]))
    rhos = [v["rho"] for v in out["inter_judge"].values()]
    state("AgreementMin", num(min(rhos)))
    state("AgreementMax", num(max(rhos)))
    # E tiers and strata
    out["e_strata"] = {"composition": es["composition"], "by_judge": es["by_judge"]}
    for t in TIERS:
        state(f"{TIER_WORD[t]}N", cnt(es["composition"][t]["n"]))
        state(f"{TIER_WORD[t]}Real", cnt(es["composition"][t]["real"]))
        state(f"{TIER_WORD[t]}Synthetic", cnt(es["composition"][t]["synthetic"]))
    for j in JUDGES:
        v = es["by_judge"][j]
        c = CAP[j]
        if v["n_scored"] != N_ALL:
            raise SystemExit("e_strata.json: a judge scored fewer than 250")
        for t in TIERS:
            state(f"{TIER_WORD[t]}{c}", num(v["tiers"][t]["mean"]))
        for stratum, word in (("pooled", "Pooled"), ("synthetic", "Synthetic"), ("real", "Real")):
            s = v[f"spearman_{stratum}"]
            state(f"EScore{word}{c}Rho", num(s["rho"]))
            state(f"EScore{word}{c}P", pval(s["p"]))
            test("Evidence and score", f"E against the score, {STRATUM_LABEL[stratum]}, {JUDGE_LABEL[j]}", "Spearman", s["n"], f"rho = {num(s['rho'])}", s["p"])
        lt = v["lowest_tier_real_vs_synthetic"]
        test("Evidence and score", f"real against synthetic at E < 0.10, {JUDGE_LABEL[j]}", "Mann-Whitney U", lt["n_real"] + lt["n_synthetic"],
             f"means {num(lt['mean_real'])} and {num(lt['mean_synthetic'])}", lt["mannwhitney_p"])
        state(f"LowestTierReal{c}", num(lt["mean_real"]))
        state(f"LowestTierSynthetic{c}", num(lt["mean_synthetic"]))
        state(f"LowestTier{c}P", pval(lt["mannwhitney_p"]))
        g = v["real_minus_synthetic"]
        state(f"GapRaw{c}", sgn(g["raw"]))
        state(f"GapAdjusted{c}", sgn(g["adjusted"]))
        state(f"GapAdjusted{c}Ci", interval(*g["adjusted_ci95"]))
    rs = [es["by_judge"][j]["spearman_real"]["rho"] for j in JUDGES]
    ss = [es["by_judge"][j]["spearman_synthetic"]["rho"] for j in JUDGES]
    state("EScoreWithinMin", num(min(rs + ss)))
    state("EScoreWithinMax", num(max(rs + ss)))
    state("EScoreWithinNotSignificant", cnt(sum(es["by_judge"][j][f"spearman_{s}"]["p"] >= 0.05 for j in JUDGES for s in ("real", "synthetic"))))
    # provider tier
    for stratum in ("synthetic", "real", "pooled"):
        for j in JUDGES:
            t = pt["tests"][f"{stratum}/{j}"]
            out["provider_tier"].setdefault(stratum, {})[j] = t
            test("Frequent organizations", f"five most frequent organizations against the rest, {STRATUM_LABEL[stratum]}, {JUDGE_LABEL[j]}", "Mann-Whitney U",
                 t["n_top5"] + t["n_tail"], f"means {num(t['mean_top5'])} and {num(t['mean_tail'])}", t["mannwhitney_p"])
            state(f"ProviderTier{stratum.capitalize()}{CAP[j]}P", pval(t["mannwhitney_p"]))
    # generation variance
    out["generation_variance"] = gv
    if gv["n"] != N_SYN:
        raise SystemExit("generation_variance.json: not 200 incidents")
    state("GenVarMeanChange", sgn(gv["mean_difference"]))
    state("GenVarMeanChangeCi", interval(*gv["mean_difference_ci95"]))
    state("GenVarAbs", num(gv["mean_abs_difference"]))
    state("GenVarAbsCi", interval(*gv["mean_abs_difference_ci95"]))
    state("GenVarIdentical", cnt(gv["identical_texts"]))
    state("GenVarRho", num(gv["spearman"]))
    # heuristic line
    out["heuristic_line"] = {}
    for j in JUDGES:
        r = rows(f"accuracy/judged_{j}.jsonl")
        line = [x["line"] for x in r.values()]
        nar = [x["narrative"] for x in r.values()]
        out["heuristic_line"][j] = {"n": len(line), "mean": statistics.mean(line), "acc_at_0.5": sum(v >= 0.5 for v in line) / len(line),
                                    "acc_at_0.7": sum(v >= 0.7 for v in line) / len(line),
                                    "narrative_minus_line": statistics.mean(a - b for a, b in zip(nar, line))}
        state(f"Line{CAP[j]}Mean", num(out["heuristic_line"][j]["mean"]))
        state(f"Line{CAP[j]}NarrativeOver", sgn(out["heuristic_line"][j]["narrative_minus_line"]))
    below = [out["heuristic_line"][j]["narrative_minus_line"] for j in JUDGES]
    state("LineBelowNarrativeMin", num(min(below)))
    state("LineBelowNarrativeMax", num(max(below)))
    D["accuracy"] = out
    return ar, rep


def importlib_import(name: str):
    import importlib
    return importlib.import_module(name)


def conditions(ar, rep):
    c = J("baselines/conditions.json")
    fs = J("baselines/fold_split/fold_split.json")
    if c["n_incidents"] != N_ALL or fs["n"] != N_ALL or fs["ranking_check"]["loo_top1_matches_recorded"] != N_ALL:
        raise SystemExit("conditions.json or fold_split.json: not 250 incidents")
    out = {"by_judge": {}, "pooled": {}, "neutral_zero_minus_pipeline": {}}
    deltas = ar.paired_deltas(ar.load_pipeline())
    series = {}
    for j in JUDGES:
        pj = c["per_judge"][j]
        rag = [d for _, d in deltas[j]["rag"]]
        if len(rag) != N_ALL:
            raise SystemExit(f"{j}: {len(rag)} RAG deltas of 250")
        series[j] = {"ids": [i for i, _ in deltas[j]["rag"]], "rag_minus_pipeline": rag}
        z, r = pj["parity_delta_zero_minus_pipe"], c["deltas"]["per_judge_rag_minus_pipe"][j]
        f4 = fs["by_judge"][j]
        out["by_judge"][j] = {
            "zero_shot": pj["zero_shot_mean"], "pipeline": pj["pipeline_mean"], "rag": pj["rag_mean"],
            "zero_minus_pipeline": {"mean": z["mean_delta"], "ci95": z["ci95_bootstrap"], "wilcoxon_p": z["p"], "n": z["n"]},
            "rag_minus_pipeline": {"mean": r["mean_delta"], "ci95": r["ci95_bootstrap"], "wilcoxon_p": r["p"], "n": r["n"]},
            "fold_4": {"rag_minus_pipeline": f4["rag_minus_pipe_4fold"], "wilcoxon_p": f4["p_4fold"], "n": f4["n"],
                       "n_changed_neighbour": f4["changed_n"], "regeneration_drift": f4["regeneration_drift_loo_local_minus_recorded"]},
            # to hundredths first: 0.35 - 0.3 is a little more than 0.05 in floating point
            "rag_helped": sum(round(d, 4) > 0.05 for d in rag), "rag_hurt": sum(round(d, 4) < -0.05 for d in rag),
            "rag_lowered": sum(d < 0 for d in rag), "rag_raised": sum(d > 0 for d in rag),
            "rag_delta_range": [min(rag), max(rag)], "oracle_gate_gain": rep["conditions"][j]["rag_minus_pipeline"]["oracle_gate_gain"]}
        t = out["by_judge"][j]
        test("Baselines", f"zero-shot against pipeline, {JUDGE_LABEL[j]}", "Wilcoxon signed-rank", z["n"], f"difference {sgn(z['mean_delta'])}", z["p"])
        test("Baselines", f"RAG against pipeline, {JUDGE_LABEL[j]}", "Wilcoxon signed-rank", r["n"], f"difference {sgn(r['mean_delta'])}", r["p"])
        test("Baselines", f"RAG against pipeline with four-fold retrieval, {JUDGE_LABEL[j]}", "Wilcoxon signed-rank", f4["n"],
             f"difference {sgn(f4['rag_minus_pipe_4fold'])}", f4["p_4fold"])
        k = CAP[j]
        state(f"Cond{k}ZeroShot", num(t["zero_shot"]))
        state(f"Cond{k}Pipeline", num(t["pipeline"]))
        state(f"Cond{k}Rag", num(t["rag"]))
        state(f"Cond{k}ZeroDiff", sgn(z["mean_delta"]))
        state(f"Cond{k}ZeroDiffCi", interval(*z["ci95_bootstrap"]))
        state(f"Cond{k}ZeroP", pval(z["p"]))
        state(f"Cond{k}RagDiff", sgn(r["mean_delta"]))
        state(f"Cond{k}RagDiffCi", interval(*r["ci95_bootstrap"]))
        state(f"Cond{k}RagP", pval(r["p"]))
        state(f"Cond{k}FoldDiff", sgn(f4["rag_minus_pipe_4fold"]))
        state(f"Cond{k}FoldP", pval(f4["p_4fold"]))
        state(f"Cond{k}RagHelped", cnt(t["rag_helped"]))
        state(f"Cond{k}RagHurt", cnt(t["rag_hurt"]))
        state(f"Cond{k}OracleGain", sgn(t["oracle_gate_gain"]))
        state(f"Cond{k}RagDriftFold", sgn(f4["regeneration_drift_loo_local_minus_recorded"]))
    pz, pr = c["deltas"]["pooled_zero_minus_pipe"], c["deltas"]["pooled_rag_minus_pipe"]
    po = rep["conditions"]["pooled_per_incident"]["rag_minus_pipeline"]
    out["pooled"] = {"zero_minus_pipeline": {"mean": pz["mean_delta"], "ci95": pz["ci95_bootstrap"], "wilcoxon_p": pz["p"], "n": pz["n"]},
                     "rag_minus_pipeline": {"mean": pr["mean_delta"], "ci95": pr["ci95_bootstrap"], "wilcoxon_p": pr["p"], "n": pr["n"]},
                     "rag_pairs_lowered": po["pairs_lowered"], "rag_pairs_raised": po["pairs_raised"], "rag_pairs": po["incident_judge_pairs"],
                     "rag_per_incident_range": po["per_incident_range"], "oracle_gate_gain": po["oracle_gate_gain"]}
    test("Baselines", "zero-shot against pipeline, pooled per incident", "Wilcoxon signed-rank", pz["n"], f"difference {sgn(pz['mean_delta'])}", pz["p"])
    test("Baselines", "RAG against pipeline, pooled per incident", "Wilcoxon signed-rank", pr["n"], f"difference {sgn(pr['mean_delta'])}", pr["p"])
    state("CondPooledZeroDiff", sgn(pz["mean_delta"]))
    state("CondPooledZeroLead", num(pz["mean_delta"]))
    state("CondPooledZeroDiffCi", interval(*pz["ci95_bootstrap"]))
    state("CondPooledZeroP", pval(pz["p"]))
    state("CondPooledRagDiff", sgn(pr["mean_delta"]))
    state("CondPooledRagDiffCi", interval(*pr["ci95_bootstrap"]))
    state("CondPooledRagP", pval(pr["p"]))
    state("CondPooledOracleGain", sgn(po["oracle_gate_gain"]))
    state("CondRagPairsLowered", cnt(po["pairs_lowered"]))
    state("CondRagPairsRaised", cnt(po["pairs_raised"]))
    state("CondRagPairs", cnt(po["incident_judge_pairs"]))
    state("CondRagRangeLow", sgn(po["per_incident_range"][0], 2))
    state("CondRagRangeHigh", sgn(po["per_incident_range"][1], 2))
    lo = min(v["rag_delta_range"][0] for v in out["by_judge"].values())
    hi = max(v["rag_delta_range"][1] for v in out["by_judge"].values())
    state("CondRagJudgeRangeLow", sgn(lo, 2))
    state("CondRagJudgeRangeHigh", sgn(hi, 2))
    state("CondFoldChanged", cnt(fs["changed_neighbour"]))
    # zero-shot of one model scored by the other two judges, against the pipeline under that judge
    neutral = []
    for m in JUDGES:
        for j in JUDGES:
            if j != m:
                d = c["zero_shot_cross"][j][m]["mean"] - c["per_judge"][j]["pipeline_mean"]
                out["neutral_zero_minus_pipeline"][f"{m}_by_{j}"] = d
                neutral.append(d)
    state("NeutralZeroLeadMin", sgn(min(neutral)))
    state("NeutralZeroLeadMax", sgn(max(neutral)))
    out["fold_split"] = {"n": fs["n"], "n_changed_neighbour": fs["changed_neighbour"], "folds": fs["folds"], "seed": fs["seed"],
                         "ranking_check": fs["ranking_check"]}
    D["conditions"] = out
    D["series"]["rag_deltas"] = series


def conditions_split(inc: dict, ar):
    """Where the zero-shot lead and the retrieval loss come from.  Both splits were made after the results were seen."""
    import check_log_leakage as audit
    deltas = ar.paired_deltas(ar.load_pipeline())
    mean3 = {k: {i: statistics.mean(dict(deltas[j][k])[i] for j in JUDGES) for i in inc} for k in ("zero", "rag")}
    out = {"zero_minus_pipeline": {}, "rag_minus_pipeline": {}}
    for word, ids in (("Real", [i for i in inc if inc[i]["real"]]), ("Synthetic", [i for i in inc if not inc[i]["real"]])):
        d = [mean3["zero"][i] for i in ids]
        out["zero_minus_pipeline"][word.lower()] = {"n": len(ids), "mean": statistics.mean(d), "ci95": boot_mean_ci(d)}
        state(f"CondZero{word}Diff", sgn(statistics.mean(d)))
        state(f"CondZero{word}DiffCi", interval(*boot_mean_ci(d)))
    rag = rows("baselines/rag.jsonl")
    near = {i: rag[i]["neighbor_id"] for i in inc}
    returned = {k: list(near.values()).count(k) for k in set(near.values())}
    crossed = [i for i in inc if not inc[i]["real"] and inc[near[i]]["real"]]
    same = J("corpus_checks/corpus_checks.json")["queries_answered_by_the_same_outage"]
    for word, ids in (("Crossed", crossed), ("Other", [i for i in inc if i not in set(crossed)]), ("All", list(inc)),
                      ("SameOutage", same), ("OtherOutage", [i for i in inc if i not in same])):
        d, docs = [mean3["rag"][i] for i in ids], [near[i] for i in ids]
        out["rag_minus_pipeline"][word.lower()] = {"n": len(ids), "mean": statistics.mean(d), "ci95_by_document": cluster_ci(d, docs)}
        state(f"CondRag{word}N", cnt(len(ids)))
        state(f"CondRag{word}Diff", sgn(statistics.mean(d)))
        state(f"CondRag{word}DocumentCi", interval(*cluster_ci(d, docs)))
    cause = {i: json.loads((INCIDENTS / i / "ground_truth.json").read_text())["root_cause"] for i in inc}
    pipe = rows("accuracy/predictions.jsonl")
    words = {"before": statistics.mean(audit.leakage_ratio(cause[near[i]], pipe[i]["narrative"]) for i in inc),
             "after": statistics.mean(audit.leakage_ratio(cause[near[i]], rag[i]["rag_pred"]) for i in inc)}
    out.update(documents_returned=len(returned), queries_of_the_most_returned=max(returned.values()), neighbor_cause_words=words)
    state("CondRagDocuments", cnt(len(returned)))
    state("CondRagMostReturned", cnt(max(returned.values())))
    state("CondRagNeighborWordsBefore", pct(words["before"], 0))
    state("CondRagNeighborWordsAfter", pct(words["after"], 0))
    D["conditions"]["splits"] = out


def rcaeval():
    r = J("rcaeval/rcaeval_results.json")
    e = J("rcaeval/evidence_explicitness.json")
    if r["graph"]["overall"]["n"] != N_RCA or r["mention"]["overall"]["n"] != N_RCA or e["n"] != N_RCA:
        raise SystemExit("rcaeval results: not 360 cases")
    variants = {"graph": "Structural", "mention": "Mention"}
    out = {"n": N_RCA, "E_mean": statistics.mean(c["E_svc"] for c in e["cases"]), "overall": {}, "by_class": {}, "median_candidates": {}, "ground_truth_among_candidates": {},
           "tests": e["tests"], "published_baselines": None}
    state("RcaevalE", num(out["E_mean"]))
    for v, w in variants.items():
        o, ch = r[v]["overall"], r[v]["overall_chance"]
        out["overall"][v] = {"avg5": o["avg@5"], "acc5": o["acc@5"], "strict_avg5": o["strict_avg@5"], "strict_acc5": o["strict_acc@5"],
                             "chance_avg5": ch["avg@5"], "chance_acc5": ch["acc@5"], "chance_strict_avg5": ch["strict_avg@5"]}
        out["median_candidates"][v] = r[v]["median_candidates"]
        out["ground_truth_among_candidates"][v] = r[v]["ground_truth_among_candidates"]
        state(f"Rcaeval{w}Avg", num(o["avg@5"]))
        state(f"Rcaeval{w}AvgChance", num(ch["avg@5"]))
        state(f"Rcaeval{w}AvgOverChance", sgn(o["avg@5"] - ch["avg@5"]))
        state(f"Rcaeval{w}Acc", num(o["acc@5"]))
        state(f"Rcaeval{w}AccChance", num(ch["acc@5"]))
        state(f"Rcaeval{w}StrictAvg", num(o["strict_avg@5"]))
        state(f"Rcaeval{w}Candidates", cnt(r[v]["median_candidates"]))
        state(f"Rcaeval{w}TruthInCandidates", pct(r[v]["ground_truth_among_candidates"]))
    # What a ranker scores that reads no telemetry but knows which services each data set breaks, in random order.
    injected = {}
    cases = rows("rcaeval/checkpoint.jsonl", "case").values()
    for c in cases:
        injected.setdefault(c["system"], set()).add(c["gt_service"])
    known = {c["case"]: statistics.mean(min(k, len(injected[c["system"]])) / len(injected[c["system"]]) for k in range(1, 6)) for c in cases}
    known_code = [known[c["case"]] for c in cases if c["class"] == "code"]
    out["known_services_ranker"] = {"avg5": statistics.mean(known.values()), "avg5_code_faults": statistics.mean(known_code),
                                    "injected_services": {s: len(v) for s, v in injected.items()}}
    state("RcaevalKnownServicesAvg", num(statistics.mean(known.values())))
    state("RcaevalCodeKnownServicesAvg", num(statistics.mean(known_code)))
    state("RcaevalInjectedServicesMin", cnt(min(map(len, injected.values()))))
    state("RcaevalInjectedServicesMax", cnt(max(map(len, injected.values()))))
    # The runs of one injection (system, service, fault) are not independent, so whole injections are resampled.
    injection = lambda c: f"{c['system']}/{c['gt_service']}/{c['fault']}"
    out["distinct_injections"] = len({injection(c) for c in cases})
    state("RcaevalInjections", cnt(out["distinct_injections"]))
    state("RcaevalCappedCases", cnt(sum(c["n_entries"] >= 8000 for c in cases)))      # max_lines_per_case of the experiment
    out["over_chance_ci95_by_injection"] = {}
    for v, w in variants.items():
        for cls, word in (*CLASS_WORD.items(), ("all", "")):
            sel = [c for c in cases if cls in ("all", c["class"])]
            for form, key in (("", ""), ("Exact", "strict_")):          # sidecars count as well; only the exact container name
                d = [statistics.mean(c[f"{v}_{key}acc@{k}"] - c[f"{v}_chance_{key}acc@{k}"] for k in range(1, 6)) for c in sel]
                ci = cluster_ci(d, [injection(c) for c in sel])
                out["over_chance_ci95_by_injection"][f"{v}/{cls}" + ("/exact name" if key else "")] = {"n": len(sel), "mean": statistics.mean(d), "ci95": ci}
                state(f"Rcaeval{word}{w}{form}OverChanceCi", interval(*ci))
                if key:
                    state(f"Rcaeval{word}{w}{form}OverChance", sgn(statistics.mean(d)))
    low = lambda name: out["over_chance_ci95_by_injection"][f"{name}/exact name"]["ci95"][0]
    if low("graph/all") > 0 or low("mention/socket/delay") > 0 or min(low(n) for n in ("graph/code", "mention/code", "mention/packet loss", "mention/cpu/mem/disk")) <= 0:
        raise SystemExit("rcaeval: with exact names the paper says that the structural variant beats chance on code faults and not overall, "
                         "and that the mention variant beats it in every class except socket and delay faults")
    for cls, word in CLASS_WORD.items():
        ec = e["by_class"][cls]
        entry = {"n": ec["n"], "E": ec["E_svc_mean"], "self_emission": ec["self_emission_rate"]}
        for v, w in variants.items():
            b = r[v]["by_class"][cls]
            entry[v] = {"avg5": b["avg@5"], "chance_avg5": b["chance"]["avg@5"], "strict_avg5": b["strict_avg@5"],
                        "chance_strict_avg5": b["chance"]["strict_avg@5"], "acc5": b["acc@5"]}
            state(f"Rcaeval{word}{w}Avg", num(b["avg@5"]))
            state(f"Rcaeval{word}{w}AvgChance", num(b["chance"]["avg@5"]))
            state(f"Rcaeval{word}{w}AvgOverChance", sgn(b["avg@5"] - b["chance"]["avg@5"]))
        out["by_class"][cls] = entry
        state(f"Rcaeval{word}N", cnt(ec["n"]))
        state(f"Rcaeval{word}E", num(ec["E_svc_mean"]))
        state(f"Rcaeval{word}SelfEmission", pct(ec["self_emission_rate"], 0))
    code = [r["mention"]["by_fault"][f] for f in ("f1", "f2", "f3", "f4", "f5")]
    out["code_faults_mention"] = {"avg5_range": [min(x["avg@5"] for x in code), max(x["avg@5"] for x in code)],
                                  "chance_avg5_range": [min(x["chance"]["avg@5"] for x in code), max(x["chance"]["avg@5"] for x in code)]}
    state("RcaevalCodeMentionLow", num(out["code_faults_mention"]["avg5_range"][0]))
    state("RcaevalCodeMentionHigh", num(out["code_faults_mention"]["avg5_range"][1]))
    state("RcaevalCodeChanceLow", num(out["code_faults_mention"]["chance_avg5_range"][0]))
    state("RcaevalCodeChanceHigh", num(out["code_faults_mention"]["chance_avg5_range"][1]))
    t = e["tests"]
    for name, kind, label, p, est in (
            ("RcaevalKruskalP", "Kruskal-Wallis", "E across the four fault classes", t["kruskal_E_svc_across_classes_p"], ""),
            ("RcaevalCodeVsResourceP", "Mann-Whitney U", "E of code faults against resource faults", t["mannwhitney_E_svc_code_vs_resource_p"], ""),
            ("RcaevalEStructuralP", "Spearman", "E against structural Avg@5", t["spearman_E_svc_vs_graph_avg5"]["p"],
             f"rho = {num(t['spearman_E_svc_vs_graph_avg5']['rho'])}"),
            ("RcaevalEMentionP", "Spearman", "E against mention Avg@5", t["spearman_E_svc_vs_mention_avg5"]["p"],
             f"rho = {num(t['spearman_E_svc_vs_mention_avg5']['rho'])}")):
        n = f"{e['by_class']['code']['n']} vs {e['by_class']['cpu/mem/disk']['n']}" if name == "RcaevalCodeVsResourceP" else N_RCA
        test("RCAEval", label, kind, n, est, p)
        state(name, pval(p))
    state("RcaevalEStructuralRho", num(t["spearman_E_svc_vs_graph_avg5"]["rho"]))
    state("RcaevalEMentionRho", num(t["spearman_E_svc_vs_mention_avg5"]["rho"]))
    out["within_system"] = ws = e["spearman_within_system"]
    if sum(v["n"] for v in ws.values()) != N_RCA:
        raise SystemExit("evidence_explicitness.json: the three systems do not add up to all cases")
    for v, w in (("graph", "Structural"), ("mention", "Mention")):
        state(f"RcaevalE{w}SystemMin", num(min(s[v] for s in ws.values())))
        state(f"RcaevalE{w}SystemMax", num(max(s[v] for s in ws.values())))
    D["rcaeval"] = out


def self_retrieval():
    g, l = J("self_retrieval/noise_sensitivity.json"), J("self_retrieval/noise_sensitivity_leaky.json")
    if g["test_count"] != N_SYN or l["test_count"] != N_SYN:
        raise SystemExit("self-retrieval files: not 200 queries")
    out = {"n_queries": N_SYN, "levels": {}}
    for k in sorted(g["noise_levels"], key=int):
        gh, lh = g["noise_levels"][k]["hits"], l["noise_levels"][k]["hits"]
        if set(gh) != set(lh) or len(gh) != N_SYN:
            raise SystemExit("self-retrieval: the two arms do not hold the same 200 queries")
        kg, kl = sum(gh.values()), sum(lh.values())
        leaky_only = sum(1 for i in gh if lh[i] and not gh[i])
        gated_only = sum(1 for i in gh if gh[i] and not lh[i])
        p = float(binomtest(min(leaky_only, gated_only), leaky_only + gated_only, 0.5).pvalue)
        if abs(kg / N_SYN - g["noise_levels"][k]["accuracy"]) > 1e-9 or abs(kl / N_SYN - l["noise_levels"][k]["accuracy"]) > 1e-9:
            raise SystemExit("self-retrieval: stored hits and stored accuracy disagree")
        out["levels"][k] = {"collection_size": g["noise_levels"][k]["collection_size"], "gated": kg / N_SYN, "gated_ci95": wilson(kg, N_SYN),
                            "leaky": kl / N_SYN, "leaky_ci95": wilson(kl, N_SYN), "leaky_only": leaky_only, "gated_only": gated_only, "mcnemar_p": p}
        test("Self-retrieval", f"leaky against gated query, {k} decoys", "McNemar exact", N_SYN,
             f"{leaky_only} leaky-only, {gated_only} gated-only", p)
        w = DECOY_WORD[int(k)]
        state(f"SelfRetrievalChance{w}", pct(5 / g["noise_levels"][k]["collection_size"]))      # top five of the collection
        state(f"SelfRetrievalGated{w}", pct(kg / N_SYN))
        state(f"SelfRetrievalLeaky{w}", pct(kl / N_SYN))
        state(f"SelfRetrievalLeakyOnly{w}", cnt(leaky_only))
        state(f"SelfRetrievalGatedOnly{w}", cnt(gated_only))
    worst = max(v["mcnemar_p"] for v in out["levels"].values())
    state("SelfRetrievalMcNemarWorstP", pval(worst))
    state("SelfRetrievalQueries", cnt(N_SYN))
    D["self_retrieval"] = out


def parser_results():
    b, lat, ep = J("parser/bertscore_report.json"), J("parser/latency_breakdown.json"), J("parser/edge_provenance.json")
    if ep["n_incidents"] != N_ALL or ep["errors"]:
        raise SystemExit("edge_provenance.json: not 250 parsed incidents")
    tries = J("parser/coverage_by_attempt.json")
    out = {"coverage": b["coverage"], "coverage_by_attempt": tries, "fidelity": b["fidelity"], "latency_ms": lat["latency_ms"], "latency_runs": lat["runs"],
           "hardware": lat["hardware"], "edge_provenance": {k: ep[k] for k in ("all", "synthetic", "real")}}
    for d, w in (("BGL", "Bgl"), ("HDFS", "Hdfs")):
        c, f = b["coverage"][d], b["fidelity"][d]
        state(f"Parser{w}Lines", cnt(c["lines_with_ground_truth"]))
        state(f"Parser{w}Covered", cnt(c["lines_parsed_by_model"]))
        state(f"Parser{w}Coverage", pct(c["fraction"]))
        state(f"Parser{w}Fallback", cnt(c["lines_supplied_by_fallback"]))
        state(f"Parser{w}NoEntry", cnt(c["lines_without_entry"]))
        state(f"Parser{w}MessageF", num(f["message"]["bertscore_f1_raw"]))
        state(f"Parser{w}ComponentF", num(f["component"]["bertscore_f1_raw"]))
        state(f"Parser{w}ComponentRescaled", num(f["component"]["bertscore_f1_rescaled"]))
        state(f"Parser{w}MessageExact", num(f["message"]["exact_match"]))
        state(f"Parser{w}ComponentExact", num(f["component"]["exact_match"]))
        state(f"Parser{w}Entries", cnt(f["message"]["n"]))
        state(f"Parser{w}MessageRescaled", num(f["message"]["bertscore_f1_rescaled"]))
        flat = lambda t: " ".join(str(t).split())
        own = [q for q in map(json.loads, need(f"parser/parse_pairs_{d}.jsonl").read_text().splitlines()) if q.get("from_model", True)]
        if len(own) != c["lines_parsed_by_model"]:
            raise SystemExit(f"parse_pairs_{d}.jsonl and bertscore_report.json disagree")
        out.setdefault("message_holds_the_true_one", {})[d] = holds = statistics.mean(flat(q["gt_message"]) in flat(q["pred_message"]) for q in own)
        state(f"Parser{w}MessageHoldsTruth", pct(holds))
        first = tries[d]["with_entry_after_attempt"]
        state(f"Parser{w}FirstAttempt", pct(first[0] / tries[d]["lines"]))
    state("ParserBglSampleLines", cnt(tries["BGL"]["sample_lines"]))
    state("ParserBglLeftOut", cnt(tries["BGL"]["sample_lines"] - tries["BGL"]["lines"]))
    state("ParserBglAlertLines", cnt(tries["BGL"]["alert_lines_in_the_sample"]))
    state("LatencyLineSeconds", format(rnd(lat["latency_ms"]["llm_parsing"]["mean"] / 1000, 2), "f"))
    state("LatencyBatchLineSeconds", format(rnd(lat["latency_ms"]["llm_parsing_per_line_in_batch_of_16"]["mean"] / 1000, 2), "f"))
    state("LatencyGraphMs", format(rnd(lat["latency_ms"]["dag_construction"]["mean"], 1), "f"))
    state("LatencyRetrievalMs", format(rnd(lat["latency_ms"]["rag_retrieval"]["mean"], 0), "f"))
    state("LatencyParsingShare", pct(lat["breakdown_percentage"]["llm_parsing"] / 100))
    state("EdgeSyntheticWithId", pct(ep["synthetic"]["entries_with_id_share"]))
    state("EdgeSyntheticFallback", pct(ep["synthetic"]["fallback_edge_share"]))
    state("EdgeRealWithId", pct(ep["real"]["entries_with_id_share"]))
    state("EdgeRealFallback", pct(ep["real"]["fallback_edge_share"]))
    state("EdgeComponentExact", pct(ep["synthetic"]["component_exact_match"]))
    state("EdgeComponentChecked", cnt(ep["synthetic"]["component_checked"]))
    D["parser"] = out


def verdict(d: dict) -> str:
    """Raters' agreement with each other minus a judge's agreement with a rater, read from its interval."""
    return "no clear difference" if d["ci95"][0] <= 0 <= d["ci95"][1] else "judge agrees more" if d["ci95"][1] < 0 else "judge agrees less"


def human():
    h = J("human_evaluation/human_eval_analysis.json")
    if h["items"] != N_RATED or h["raters"] != 3:
        raise SystemExit("human_eval_analysis.json: not 150 texts from 3 raters")
    if "human_vs_judge" not in h:
        raise SystemExit("human_eval_analysis.json has no judge section: run analyze_human_eval.py after the judges scored the rated texts")
    s10 = J("human_evaluation/judge_vs_rater_agreement.json")
    if s10["n_items"] != N_RATED or s10["n_incidents"] != N_REAL:
        raise SystemExit("judge_vs_rater_agreement.json: not 150 texts of 50 incidents")
    clean = s10["flaws_left_out"]
    out = {"raters": h["raters"], "items": h["items"], "fleiss_kappa": h["fleiss_kappa"], "weighted_kappa_quadratic": h["weighted_kappa_mean"]["quadratic"],
           "weighted_kappa_quadratic_pairs": h["weighted_kappa_pairwise"]["quadratic"], "krippendorff_alpha": h["krippendorff_alpha_interval"],
           "conditions": h["conditions"], "human_vs_judge": h["human_vs_judge"], "judge_vs_rater": s10["judges"],
           "judge_vs_rater_flaws_left_out": clean, "single_ratings_0_1_2": s10["single_ratings_0_1_2"]}
    state("HumanTextsFlawsLeftOut", cnt(clean["n_items"]))
    levels = {j: len({row[c] for row in rows(f"human_evaluation/judged_{j}.jsonl").values() for c in ("zero_shot", "baseline", "rag")}) for j in JUDGES}
    out["judge_score_levels"] = levels
    state("JudgeLevelsMin", cnt(min(levels.values())))
    state("JudgeLevelsMax", cnt(max(levels.values())))
    state("HumanFleiss", num(h["fleiss_kappa"]))
    state("HumanKappa", num(h["weighted_kappa_mean"]["quadratic"]))
    for name, v in zip(("A", "B", "C"), h["weighted_kappa_pairwise"]["quadratic"]):
        state(f"HumanKappaPair{name}", num(v))
    state("HumanAlpha", num(h["krippendorff_alpha_interval"]))
    for cond, word in (("zero_shot", "ZeroShot"), ("baseline", "Pipeline"), ("rag", "Rag")):
        c = h["conditions"][cond]
        state(f"Human{word}Full", pct(c["full_median"], 0))
        state(f"Human{word}Partial", pct(c["partial_median"], 0))
        state(f"Human{word}Mean", num(c["mean_all_ratings"], 2))
        state(f"Human{word}ShareOfFullCredit", pct(c["mean_all_ratings"] / 2, 0))
    single = s10["single_ratings_0_1_2"]
    state("HumanSingleRatings", cnt(sum(single)))
    for n, word in zip(single, ("Wrong", "Partly", "Correct")):
        state(f"HumanSingle{word}", pct(n / sum(single), 0))
    for j in JUDGES:
        v, w = h["human_vs_judge"][j], s10["judges"][j]
        c = CAP[j]
        state(f"HumanJudge{c}Rho", num(v["spearman_rho"]))
        state(f"HumanJudge{c}RhoCi", interval(*v["rho_ci95_incident_clustered"]))
        state(f"HumanJudge{c}WithRater", num(w["judge_to_rater"]))
        state(f"HumanJudge{c}RaterToRater", num(w["rater_to_rater"]))
        state(f"HumanJudge{c}Diff", sgn(w["difference"]["observed"]))
        state(f"HumanJudge{c}DiffCi", interval(*w["difference"]["ci95"]))
        state(f"HumanJudge{c}DiffMatched", sgn(w["difference_matched"]["observed"]))
        state(f"HumanJudge{c}DiffMatchedCi", interval(*w["difference_matched"]["ci95"]))
        state(f"HumanJudge{c}Verdict", verdict(w["difference"]))
        x = clean["judges"][j]["difference"]
        state(f"HumanJudge{c}DiffFlawsLeftOut", sgn(x["observed"]))
        state(f"HumanJudge{c}DiffFlawsLeftOutCi", interval(*x["ci95"]))
        state(f"HumanJudge{c}Mean", num(w["mean_score"]))
        for band, word in (("below 0.1", "Low"), ("0.1 to 0.5", "Middle"), ("0.5 or more", "High")):
            b = w["score_bands"][band]
            state(f"HumanBand{c}{word}N", cnt(b["n"]))
            state(f"HumanBand{c}{word}Partly", cnt(b["at_least_partly_correct"]))
            state(f"HumanBand{c}{word}Correct", cnt(b["correct"]))
    for band, word in (("below 0.1", "Low"), ("0.1 to 0.5", "Middle"), ("0.5 or more", "High")):
        total = {k: sum(s10["judges"][j]["score_bands"][band][k] for j in JUDGES) for k in ("n", "at_least_partly_correct", "correct")}
        for k, W in (("n", "N"), ("at_least_partly_correct", "Partly"), ("correct", "Correct")):
            state(f"HumanBandAll{word}{W}", cnt(total[k]))
    state("HumanRaterToRater", num(s10["judges"]["claude"]["rater_to_rater"]))
    state("HumanRaterToMeanOfOthers", num(s10["judges"]["claude"]["rater_to_mean_of_others"]))
    D["human_evaluation"] = out
    return h, s10


def reproducibility(cks: dict):
    import scipy
    rt = {}
    for rel in ("accuracy/predictions.jsonl", "positive_control/predictions.jsonl", "same_generator/predictions.jsonl",
                "same_family/narratives.jsonl", "baselines/rag.jsonl"):
        for r in rows(rel).values():
            if "runtime" in r:
                rt.setdefault(rel, set()).add(json.dumps(r["runtime"], sort_keys=True))
    merged = {}
    for rel, vals in rt.items():
        if len(vals) != 1:
            raise SystemExit(f"{rel}: more than one runtime recorded")
        merged.update(json.loads(next(iter(vals))))
    judge_models = {}
    for j in JUDGES:
        names = {r["judge_model"] for r in rows(f"accuracy/judged_{j}.jsonl").values()}
        if len(names) != 1:
            raise SystemExit(f"accuracy/judged_{j}.jsonl: more than one judge model")
        judge_models[j] = names.pop()
    gen = {r["model"] for r in rows("same_generator/generation.jsonl").values()}
    settings = {json.dumps(r["settings"], sort_keys=True) for r in rows("accuracy/predictions.jsonl").values()}
    if len(gen) != 1 or len(settings) != 1:
        raise SystemExit("more than one log-writer model or generation setting recorded")
    # the writer's settings are CONFIG in regenerate_symptom_logs.py, the context OLLAMA_NUM_CTX in app/backend/app/config.py
    D["reproducibility"] = {"ollama": merged["ollama"], "pipeline_model": "llama3.2:3b", "pipeline_model_digest": merged["llama3.2:3b"],
                            "embedding_model": "nomic-embed-text", "embedding_model_digest": merged["nomic-embed-text"],
                            "judge_models": judge_models, "log_writer_model": gen.pop(), "leaky_writer_model": "llama3.2:3b",
                            "log_writer_temperature": 0.7, "log_writer_attempts": 6,
                            "narrative_context_tokens": 8192,
                            "generation_settings": json.loads(settings.pop()),
                            "bootstrap_resamples": BOOT, "seed": SEED, "python": platform.python_version(), "numpy": np.__version__,
                            "scipy": scipy.__version__, "files_checked": cks}
    r = D["reproducibility"]
    state("ReproOllama", r["ollama"])
    state("ReproPipelineModel", r["pipeline_model"])
    state("ReproPipelineDigest", r["pipeline_model_digest"][:12])
    state("ReproEmbeddingModel", r["embedding_model"])
    state("ReproEmbeddingDigest", r["embedding_model_digest"][:12])
    state("ReproLogWriter", r["log_writer_model"])
    state("ReproJudgeClaude", judge_models["claude"])
    state("ReproJudgeLlama", judge_models["llama"])
    state("ReproJudgeQwen", judge_models["qwen"])
    state("ReproBootstrap", cnt(BOOT))
    state("ReproSeed", str(SEED))
    state("ReproPython", r["python"])
    state("ReproNumpy", r["numpy"])
    state("ReproScipy", r["scipy"])


def tests_summary():
    ps = [t["p"] for t in TESTS]
    adj = holm(ps)
    for t, a in zip(TESTS, adj):
        t["p_holm"] = a
    # the text names every result that loses its significance under the correction
    lost = sorted((t["family"], t["comparison"]) for t in TESTS if t["p"] < 0.05 <= t["p_holm"])
    if lost != sorted(LOST_UNDER_HOLM):
        raise SystemExit(f"the text names other results as lost under the Holm correction: {lost}")
    D["significance_tests"] = {"count": len(TESTS), "below_0.05": sum(p < 0.05 for p in ps), "holm_below_0.05": sum(a < 0.05 for a in adj),
                               "list": TESTS}
    state("NumTests", cnt(len(TESTS)))
    state("NumTestsSignificant", cnt(sum(p < 0.05 for p in ps)))
    state("NumTestsSignificantHolm", cnt(sum(a < 0.05 for a in adj)))
    state("NumTestsFamilies", cnt(len({t["family"] for t in TESTS})))


def answers(paired: list):
    """What the pipeline's answers state, without a judge, and whether the judges are consistent on them.
    Nobody rated the answers from leaky logs, so the second part shows consistency and not correctness."""
    import check_log_leakage as audit
    text = {"leaky": rows("positive_control/predictions.jsonl"), "same_generator": rows("same_generator/predictions.jsonl"),
            "gated": rows("accuracy/predictions.jsonl")}
    cause = {i: json.loads((INCIDENTS / i / "ground_truth.json").read_text())["root_cause"] for i in paired}
    share = {a: [audit.leakage_ratio(cause[i], r[i]["narrative"]) for i in paired] for a, r in text.items()}
    judged = {j: rows(f"positive_control/multi_judge/judged_{j}.jsonl") for j in JUDGES}
    score = {a: {j: [judged[j][i][a] for i in paired] for j in JUDGES} for a in text}
    out = {"n": len(paired)}
    for a, w in (("leaky", "Leaky"), ("same_generator", "SameGenerator"), ("gated", "Gated")):
        d = [x - y for x, y in zip(share[a], share["gated"])]
        out[a] = {"share_of_cause_words": statistics.mean(share[a]), "minus_gated": statistics.mean(d), "minus_gated_ci95": boot_mean_ci(d),
                  "judges_agree_rho": {f"{j}-{k}": float(spearmanr(score[a][j], score[a][k])[0]) for j, k in itertools.combinations(JUDGES, 2)},
                  "score_with_share_rho": {j: float(spearmanr(score[a][j], share[a])[0]) for j in JUDGES}}
        state(f"AnswerWords{w}", num(out[a]["share_of_cause_words"], 2))
        state(f"JudgesAgree{w}Min", num(min(out[a]["judges_agree_rho"].values()), 2))
        state(f"JudgesAgree{w}Max", num(max(out[a]["judges_agree_rho"].values()), 2))
    state("AnswerWordsDiff", sgn(out["leaky"]["minus_gated"], 2))
    state("AnswerWordsDiffCi", interval(*out["leaky"]["minus_gated_ci95"], 2))
    state("ScoreWithWordsMin", num(min(out["leaky"]["score_with_share_rho"].values()), 2))
    state("ScoreWithWordsMax", num(max(out["leaky"]["score_with_share_rho"].values()), 2))
    D["answers"] = out


def extras(inc: dict, paired: list):
    """Checks a reader can ask for: the dose response on the range the gate leaves, whether the reader order survives the leak,
    and an interval that resamples organizations instead of incidents."""
    ser = D["series"]["dose"]
    E = np.asarray(ser["E"], float)
    common = E <= GATE
    D["dose_response"]["leaky_common_range"] = {"n": int(common.sum())}
    state("DoseLeakyCommonN", cnt(int(common.sum())))
    for j in JUDGES:
        rho, p = spearmanr(E[common], np.asarray(ser[j], float)[common])
        D["dose_response"]["leaky_common_range"][j] = {"rho": float(rho), "p": float(p)}
        state(f"DoseLeakyCommon{CAP[j]}Rho", num(rho))
        state(f"DoseLeakyCommon{CAP[j]}P", pval(p))
        test("Dose response", f"E of the leaky logs with E at most the gate against the score, {JUDGE_LABEL[j]}", "Spearman",
             int(common.sum()), f"rho = {num(rho)}", p)
    rd = D["inflation"]["readers"]
    words = list(rd)
    tau, p_tau = kendalltau([rd[w]["leaky"] for w in words], [rd[w]["gated"] for w in words])
    D["inflation"]["reader_order_kendall"] = {"tau": float(tau), "p": float(p_tau), "readers": words}
    state("ReaderRankKendall", num(tau, 2))
    for j in JUDGES:
        by = D["inflation"]["readers_by_judge"][j]
        t = float(kendalltau([by[w]["leaky"] for w in words], [by[w]["gated"] for w in words])[0])
        D["inflation"]["reader_order_kendall"][j] = t
        state(f"ReaderRankKendall{CAP[j]}", num(t, 2))
    for other, W in (("Content", "Content"), ("Random", "Random")):
        for arm, A in (("leaky", "Leaky"), ("gated", "Gated")):
            state(f"GapPipelineOver{W}{A}", num(rd["Pipeline"][arm] - rd[other][arm]))
    # organizations as the unit of resampling
    orgs = sorted({inc[i]["company"] for i in paired})
    index = {o: k for k, o in enumerate(orgs)}
    which = np.array([index[inc[i]["company"]] for i in paired])
    D["inflation"]["cluster_bootstrap"] = {"organizations": len(orgs)}
    state("ClusterOrganizations", cnt(len(orgs)))
    rng = np.random.default_rng(SEED)
    draw = rng.integers(0, len(orgs), size=(BOOT, len(orgs)))
    for j in JUDGES:
        r = rows(f"positive_control/multi_judge/judged_{j}.jsonl")
        leaky = np.bincount(which, weights=[r[i]["leaky"] for i in paired], minlength=len(orgs))
        gated = np.bincount(which, weights=[r[i]["gated"] for i in paired], minlength=len(orgs))
        ratios = leaky[draw].sum(axis=1) / gated[draw].sum(axis=1)
        ci = [float(np.percentile(ratios, 2.5)), float(np.percentile(ratios, 97.5))]
        D["inflation"]["cluster_bootstrap"][j] = {"ratio_ci95_percentile": ci}
        state(f"ClusterRatio{CAP[j]}Ci", interval(*ci, ratio_fmt=True))
        D["inflation"]["cluster_bootstrap"][j]["same_generator_difference_ci95"] = cluster_ci(
            [r[i]["same_generator"] - r[i]["gated"] for i in paired], [inc[i]["company"] for i in paired])
    low = min([D["inflation"]["cluster_bootstrap"][j]["same_generator_difference_ci95"][0] for j in JUDGES]
              + [v[j]["same_generator"]["difference_ci95"][0] for v in D["corpus_checks"]["sets"].values() for j in JUDGES])
    if low <= 0:
        raise SystemExit("same generator: an interval over organizations or without the flawed records includes zero, and the paper says that none does")
    state("SameGeneratorChecksLowestBound", sgn(low))

def real_logs_by_organization(inc: dict):
    """E against the score on the real logs with organizations resampled: two of them supply two-thirds of these logs."""
    by_org = {}
    for i in sorted(k for k in inc if inc[k]["real"]):
        by_org.setdefault(inc[i]["company"], []).append(i)
    groups = list(by_org.values())
    rng = np.random.default_rng(SEED)
    picks = [[i for g in rng.integers(0, len(groups), len(groups)) for i in groups[g]] for _ in range(BOOT)]
    D["accuracy"]["e_strata"]["spearman_real_by_organization"] = out = {"organizations": len(groups)}
    for j in JUDGES:
        r = rows(f"accuracy/judged_{j}.jsonl")
        out[j] = [float(v) for v in np.nanpercentile([spearmanr([inc[i]["E_gated"] for i in p], [r[i]["narrative"] for i in p])[0] for p in picks], [2.5, 97.5])]
        state(f"EScoreReal{CAP[j]}OrganizationCi", interval(*out[j]))
    if min(out[j][0] for j in JUDGES) <= 0:
        raise SystemExit("E against the score on the real logs: an interval over organizations includes zero, and the paper says that none does")
    state("RealOrganizations", cnt(len(groups)))
    state("EScoreRealOrganizationLowestBound", num(min(out[j][0] for j in JUDGES)))


def outside_datasets():
    s = J("outside_datasets/outside_datasets.json")
    sls, caa = s["sls_bench"], s["cloudanobench"]
    if sls["all_rows"]["n"] != 90 or caa["all"]["n"] != caa["cases_used"]:
        raise SystemExit("outside_datasets.json: unexpected item counts")
    D["outside_datasets"] = {"sls_bench": {"n": sls["all_rows"]["n"], "mean_E": sls["all_rows"]["mean_E"], "median_E": sls["all_rows"]["median_E"],
                                           "at_gate": sls["all_rows"]["n_at_or_above_gate"], "shuffled_mean_E": sls["all_rows"]["shuffled"]["mean_E"],
                                           "rows": sls["log_rows"]["total"]},
                             "cloudanobench": {"n": caa["cases_used"], "anomaly_mean_E": caa["anomaly"]["mean_E"],
                                               "anomaly_shuffled_mean_E": caa["anomaly"]["shuffled"]["mean_E"], "normal_mean_E": caa["normal"]["mean_E"]},
                             "revisions": {k: v["commit"] for k, v in s["metadata"]["sources"].items()}}
    state("OutsideSlsItems", cnt(sls["all_rows"]["n"]))
    state("OutsideSlsRows", cnt(sls["log_rows"]["total"]))
    state("OutsideSlsMeanE", num(sls["all_rows"]["mean_E"]))
    state("OutsideSlsMedianE", num(sls["all_rows"]["median_E"]))
    state("OutsideSlsAtGate", cnt(sls["all_rows"]["n_at_or_above_gate"]))
    state("OutsideSlsShuffledE", num(sls["all_rows"]["shuffled"]["mean_E"]))
    state("OutsideCaaCases", cnt(caa["cases_used"]))
    state("OutsideCaaAnomalyE", num(caa["anomaly"]["mean_E"]))
    state("OutsideCaaAnomalyShuffledE", num(caa["anomaly"]["shuffled"]["mean_E"]))
    state("OutsideCaaShufflesAtLeast", pct(caa["anomaly"]["shuffled"]["p_shuffled_mean_at_least_observed"], 0))
    state("OutsideCaaNormalE", num(caa["normal"]["mean_E"]))
    state("OutsideSlsRevision", s["metadata"]["sources"]["sls_bench"]["commit"][:12])
    state("OutsideCaaRevision", s["metadata"]["sources"]["cloudanobench"]["commit"][:12])


# ---------------------------------------------------------------- tables ---
def described(inc: dict, paired: list, real: list):
    """Counts the text states about the corpus, the gate, the judges and the outside datasets."""
    companies = [r["company"] for r in inc.values()]
    top5 = sorted((companies.count(c) for c in set(companies)), reverse=True)[:5]
    lines = [sum(bool(l.strip()) for l in (INCIDENTS / i / "logs.txt").read_text().splitlines()) for i in real]
    sweep = {a: [sum(inc[i][f"E_{a}"] > c for i in paired) for c in (0.25, GATE, 0.45)] for a in ("leaky", "gated")}
    case = rows("positive_control/multi_judge/judged_claude.jsonl")["incident_015"]
    outside = J("outside_datasets/outside_datasets.json")
    sls, caa = outside["sls_bench"]["cause_content_words"], outside["cloudanobench"]
    within = [D["accuracy"]["provider_tier"][s][j]["mannwhitney_p"] for s in ("synthetic", "real") for j in JUDGES]
    batch_ms = J("parser/latency_breakdown.json")["latency_ms"]["llm_parsing_per_line_in_batch_of_16"]["mean"]
    D["described"] = {"organizations": len(set(companies)), "top_five_share": sum(top5) / len(inc), "real_log_lines": sorted(lines),
                      "ceiling_sweep": sweep, "incident_015": {a: case[a] for a in ("leaky", "gated")}}
    state("CorpusOrganizations", cnt(len(set(companies))))
    state("CorpusTopFiveShare", pct(sum(top5) / len(inc), 0))
    state("CorpusShortestExcerpt", cnt(min(lines)))
    state("CorpusShortExcerpts", cnt(sum(n <= 8 for n in lines)))
    for a, w in (("leaky", "Leaky"), ("gated", "Gated")):
        for n, c in zip(sweep[a], ("Low", "Mid", "High")):
            state(f"Sweep{w}{c}", cnt(n))
        state(f"Case{w}", num(case[a], 2))
    state("RetestLargestShift", num(max(abs(D["judge_test_retest"][j]["mean_change"]) for j in JUDGES)))
    state("ProviderTierWithinSmallestP", num(min(within), 2))
    tier = [D["accuracy"]["provider_tier"]["real"][j]["mean_top5"] - D["accuracy"]["provider_tier"]["real"][j]["mean_tail"] for j in JUDGES]
    state("ProviderTierRealDiffMin", sgn(min(tier)))
    state("ProviderTierRealDiffMax", sgn(max(tier)))
    state("CorpusUndated", cnt(sum(not r["dated"] for r in inc.values())))
    state("CorpusDated", cnt(sum(r["dated"] for r in inc.values())))
    state("LatencyLongIncidentMinutes", num(500 * batch_ms / 60_000, 0))
    state("OutsideSlsCauseMin", cnt(sls["min"]))
    state("OutsideSlsCauseMax", cnt(sls["max"]))
    state("OutsideCaaCauseMin", cnt(caa["cause_content_words"]["min"]))
    state("OutsideCaaCauseMax", cnt(caa["cause_content_words"]["max"]))
    state("OutsideCaaLeftOut", cnt(caa["cases_left_out_no_description"]))
    state("OutsideCaaFiles", cnt(caa["cases_used"] + caa["cases_left_out_no_description"]))


def with_ci(v, ci, d=3, signed=False):
    return f"{sgn(v, d) if signed else num(v, d)} {interval(*ci, d)}"


PER_JUDGE = [JUDGE_LABEL[j] for j in JUDGES]
RATIO_COLUMNS = ["other logs", "gated", "ratio [95% CI]", "difference [95% CI]"]
HEADER = {
    "tab_human_judges": ["comparison", "Spearman rho with the raters [95% CI]", "Spearman rho with one rater (mean over the three)",
                         "two raters with each other minus judge with one rater [95% CI]", "reading"],
    "tab_inflation_judges": ["logs compared with gated", "judge", *RATIO_COLUMNS],
    "tab_readers": ["reader", "leaky", *RATIO_COLUMNS[1:]],
    "tab_accuracy": ["judge", "mean [95% CI]", "share at 0.5 or more", "share at 0.7 or more", "real mean", "synthetic mean", "p, real against synthetic"],
    "tab_e_strata": ["row", "stratum", "n", *PER_JUDGE],
    "tab_masking": ["judge", "leaky", "cause words masked", "other words masked", "gated", "share of the gap removed by cause words [95% CI]",
                    "share of the gap removed by other words [95% CI]"],
    "tab_baselines": ["judge", "zero-shot", "pipeline", "RAG", "zero-shot minus pipeline (p)", "RAG minus pipeline (p)",
                      "RAG minus pipeline, four-fold retrieval (p)"],
    "tab_rcaeval": ["fault class", "n", "E", *[f"{v} {k}" for v in ("structural", "mention")
                                               for k in ("Avg@5", "Avg@5 by chance", "exact-name Avg@5", "exact-name Avg@5 by chance")]],
    "tab_tests": ["family", "comparison", "test", "n", "estimate", "p", "Holm-corrected p"],
    "tab_tests_summary": ["family", "tests", "smallest p", "largest p", "p below 0.05", "Holm-corrected p below 0.05"],
    "tab_reproducibility": ["item", "value"],
}


def tables() -> dict:
    """name -> (header, rows); an empty label repeats the one above."""
    T = {}
    H = D["human_evaluation"]
    rows_ = [(JUDGE_LABEL[j], with_ci(H["human_vs_judge"][j]["spearman_rho"], H["human_vs_judge"][j]["rho_ci95_incident_clustered"]),
              num(H["judge_vs_rater"][j]["judge_to_rater"]),
              with_ci(H["judge_vs_rater"][j]["difference"]["observed"], H["judge_vs_rater"][j]["difference"]["ci95"], signed=True),
              verdict(H["judge_vs_rater"][j]["difference"])) for j in JUDGES]
    r0 = H["judge_vs_rater"]["claude"]
    rows_.append(("Two raters with each other", "", num(r0["rater_to_rater"]), "", ""))
    rows_.append(("Rater with the mean of the other two", num(r0["rater_to_mean_of_others"]), "", "", ""))
    T["tab_human_judges"] = rows_

    I = D["inflation"]["pipeline_by_judge"]
    S = D["same_generator"]["by_judge"]
    T["tab_inflation_judges"] = [
        *[("leaky", JUDGE_LABEL[j], num(I[j]["leaky"]), num(I[j]["gated"]), f"{ratio(I[j]['ratio'])} {interval(*I[j]['ratio_ci95_bca'], ratio_fmt=True)}",
           with_ci(I[j]["difference"], I[j]["difference_ci95"], signed=True)) for j in JUDGES],
        *[("same-generator", JUDGE_LABEL[j], num(S[j]["same_generator_mean"]), num(S[j]["gated_mean"]), f"{ratio(S[j]['ratio'])} {interval(*S[j]['ratio_ci95'], ratio_fmt=True)}",
           with_ci(S[j]["difference"], S[j]["difference_ci95"], signed=True)) for j in JUDGES]]

    R = D["inflation"]["readers"]
    T["tab_readers"] = [(READERS[k][1], num(R[READERS[k][0]]["leaky"]), num(R[READERS[k][0]]["gated"]),
                         f"{ratio(R[READERS[k][0]]['ratio'])} {interval(*R[READERS[k][0]]['ratio_ci95_bca'], ratio_fmt=True)}",
                         with_ci(R[READERS[k][0]]["difference"], R[READERS[k][0]]["difference_ci95"], signed=True)) for k in READERS]

    A = D["accuracy"]["by_judge"]
    T["tab_accuracy"] = [(JUDGE_LABEL[j], with_ci(A[j]["mean"], A[j]["mean_ci95"]), pct(A[j]["acc_at_0.5"]), pct(A[j]["acc_at_0.7"]),
                          num(A[j]["real_mean"]), num(A[j]["synthetic_mean"]), pval(A[j]["real_vs_synthetic_mannwhitney_p"], True)) for j in JUDGES]

    E = D["accuracy"]["e_strata"]
    t7 = []
    for t in TIERS:
        c = E["composition"][t]
        t7.append((t, "pooled", cnt(c["n"]), *[num(E["by_judge"][j]["tiers"][t]["mean"]) for j in JUDGES]))
        for s, n in (("synthetic", c["synthetic"]), ("real", c["real"])):
            cells = [num(E["by_judge"][j]["tiers"][t][s]["mean"]) if n else "--" for j in JUDGES]
            t7.append(("", s, cnt(n), *cells))
    for s, label, n in (("pooled", "pooled", N_ALL), ("synthetic", "synthetic", N_SYN), ("real", "real", N_REAL)):
        t7.append(("Spearman rho of E with score" if s == "pooled" else "", label, cnt(n),
                   *[f"{num(E['by_judge'][j]['spearman_' + s]['rho'])} ({pval(E['by_judge'][j]['spearman_' + s]['p'], True)})" for j in JUDGES]))
    t7.append(("Real minus synthetic", "raw", cnt(N_ALL), *[sgn(E["by_judge"][j]["real_minus_synthetic"]["raw"]) for j in JUDGES]))
    t7.append(("", "adjusted for E", cnt(N_ALL),
               *[with_ci(E["by_judge"][j]["real_minus_synthetic"]["adjusted"], E["by_judge"][j]["real_minus_synthetic"]["adjusted_ci95"], signed=True)
                 for j in JUDGES]))
    T["tab_e_strata"] = t7

    X = D["masking_control"]["by_judge"]
    share = lambda v: f"{pct(v['mean'])} [{pct(v['ci95'][0])}, {pct(v['ci95'][1])}]"
    T["tab_masking"] = [(JUDGE_LABEL[j], num(X[j]["means"]["leaky"]), num(X[j]["means"]["masked_words"]), num(X[j]["means"]["masked_other"]), num(X[j]["means"]["gated"]),
                         share(X[j]["share_of_gap_removed_cause_words"]), share(X[j]["share_of_gap_removed_other_words"])) for j in JUDGES]

    C = D["conditions"]
    t8 = []
    for j in JUDGES:
        v = C["by_judge"][j]
        t8.append((JUDGE_LABEL[j], num(v["zero_shot"]), num(v["pipeline"]), num(v["rag"]),
                   f"{sgn(v['zero_minus_pipeline']['mean'])} ({pval(v['zero_minus_pipeline']['wilcoxon_p'], True)})",
                   f"{sgn(v['rag_minus_pipeline']['mean'])} ({pval(v['rag_minus_pipeline']['wilcoxon_p'], True)})",
                   f"{sgn(v['fold_4']['rag_minus_pipeline'])} ({pval(v['fold_4']['wilcoxon_p'], True)})"))
    P = C["pooled"]
    t8.append(("Pooled per incident", "", "", "",
               f"{sgn(P['zero_minus_pipeline']['mean'])} ({pval(P['zero_minus_pipeline']['wilcoxon_p'], True)})",
               f"{sgn(P['rag_minus_pipeline']['mean'])} ({pval(P['rag_minus_pipeline']['wilcoxon_p'], True)})", ""))
    T["tab_baselines"] = t8

    X = D["rcaeval"]
    SCORES = ("avg5", "chance_avg5", "strict_avg5", "chance_strict_avg5")
    t9 = []
    for cls in CLASS_WORD:
        c = X["by_class"][cls]
        t9.append((CLASS_LABEL[cls], cnt(c["n"]), num(c["E"]), *[num(c[v][k]) for v in ("graph", "mention") for k in SCORES]))
    o = X["overall"]
    t9.append(("All cases", cnt(N_RCA), num(X["E_mean"]), *[num(o[v][k]) for v in ("graph", "mention") for k in SCORES]))
    T["tab_rcaeval"] = t9

    T["tab_tests"] = [(t["family"], t["comparison"], t["test"], cnt(t["n"]) if isinstance(t["n"], int) else t["n"], t["estimate"] or "--",
                       pval(t["p"], True), pval(t["p_holm"], True)) for t in TESTS]
    fam = {}
    for t in TESTS:
        fam.setdefault(t["family"], []).append(t)
    T["tab_tests_summary"] = [(f, cnt(len(v)), pval(min(t["p"] for t in v), True), pval(max(t["p"] for t in v), True),
                               cnt(sum(t["p"] < 0.05 for t in v)), cnt(sum(t["p_holm"] < 0.05 for t in v)))
                           for f, v in fam.items()]
    T["tab_tests_summary"].append(("All", cnt(len(TESTS)), pval(min(t["p"] for t in TESTS), True), pval(max(t["p"] for t in TESTS), True),
                                   cnt(sum(t["p"] < 0.05 for t in TESTS)), cnt(sum(t["p_holm"] < 0.05 for t in TESTS))))

    r = D["reproducibility"]
    T["tab_reproducibility"] = [
        ("Pipeline model", f"{r['pipeline_model']}, digest {r['pipeline_model_digest'][:12]}"),
        ("Served by", f"Ollama {r['ollama']}; temperature 0; seed 0 for parsing and {r['generation_settings']['seed']} for the narrative; "
                      f"context of {cnt(r['narrative_context_tokens'])} tokens for the narrative and the rewrite"),
        ("Embedding model", f"{r['embedding_model']} v1.5, digest {r['embedding_model_digest'][:12]}"),
        ("Writer of the gated and the same-generator logs", f"{r['log_writer_model']}; temperature {r['log_writer_temperature']}; up to {r['log_writer_attempts']} attempts in a run"),
        ("Writer of the leaky logs", f"{r['leaky_writer_model']}; temperature {r['log_writer_temperature']}; one attempt"),
        *[(f"Judge, {CAP[j]}", r["judge_models"][j]) for j in JUDGES],
        ("Bootstrap", f"{cnt(r['bootstrap_resamples'])} resamples, seed {r['seed']}"),
        ("Software", f"Python {r['python']}, NumPy {r['numpy']}, SciPy {r['scipy']}"),
        ("Incidents", f"{N_ALL} ({N_REAL} with real logs); {N_FOLD} whose neighbor changes in the four-fold split; {N_RCA} RCAEval cases"),
    ]
    return {name: (HEADER[name], rows_) for name, rows_ in T.items()}


# ----------------------------------------------------------------- main ---
def check_stated():
    """The numbers the paper cannot do without are there, and the sample sizes are the designed ones."""
    needed = ["InflationClaudeRatio", "InflationLlamaRatio", "InflationQwenRatio", "ReaderRandomRatio", "ReaderSeverityRatio",
              "DoseClaudeRho", "WithheldClaudeDiff", "CondPooledRagDiff", "RcaevalMentionAvg", "RcaevalStructuralAvgChance",
              "SelfRetrievalGatedZero", "SelfRetrievalLeakyZero", "HumanJudgeClaudeDiffCi", "HumanRaterToRater", "NumTests",
              "TierLowClaude", "GapAdjustedQwen", "ParserBglCoverage", "ReproPipelineDigest"]
    missing = [n for n in needed if n not in STATED]
    assert not missing, f"missing: {missing}"
    assert re.fullmatch(r"\d+\.\d\d×", STATED["InflationClaudeRatio"])
    assert STATED["NumIncidents"] == "250" and STATED["NumPaired"] == "200" and STATED["NumReal"] == "50"


def write_csv(path: Path, header: list, body):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *body])


def write(out: Path, T: dict):
    out.mkdir(parents=True, exist_ok=True)
    (out / "numbers.json").write_text(json.dumps(tidy(D), indent=2, sort_keys=True, allow_nan=False) + "\n")
    write_csv(out / "numbers.csv", ["name", "value"], sorted(STATED.items()))
    columns = ["family", "comparison", "test", "n", "estimate", "p", "p_holm"]
    write_csv(out / "tests.csv", columns, ([t[c] for c in columns] for t in TESTS))
    for name, (header, body) in T.items():
        write_csv(out / f"{name}.csv", header, body)


def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("out", nargs="?", type=Path, help="folder to write numbers.json and the csv files into")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    selftest()
    if args.selftest:
        return
    if not args.out:
        ap.error("OUT_DIR is required")
    cks = check_files()
    inc = incidents()
    real, syn, paired = corpus(inc)
    corpus_checks()
    leakage(inc, paired, real)
    dose_response(inc, paired)
    inflation(paired)
    extras(inc, paired)
    outside_datasets()
    test_retest(paired)
    same_generator(paired)
    passing_same_generator(paired)
    short_acronyms(paired)
    cause_masking()
    masking_control()
    repeat_generation()
    meaning_check()
    withheld_and_family()
    ar, rep = accuracy()
    benchmark_without_weak_causes()
    conditions(ar, rep)
    conditions_split(inc, ar)
    real_logs_by_organization(inc)
    rcaeval()
    self_retrieval()
    parser_results()
    human()
    answers(paired)
    described(inc, paired, real)
    reproducibility(cks)
    tests_summary()
    D["meta"] = {"results_folder": "research/results", "bootstrap_resamples": BOOT, "seed": SEED}
    check_stated()
    T = tables()
    write(args.out, T)
    print(f"wrote {len(STATED)} stated numbers, {len(T)} tables and numbers.json to {args.out}; {len(TESTS)} significance tests")


if __name__ == "__main__":
    main()
