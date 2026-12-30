#!/usr/bin/env python3
"""
Replay gate: has a judge drifted since it scored a table?

Before a run fills the gaps of a table that a judge has already scored, this
re-judges 20 rows of that table that have a score, with the same prompt and
settings, and counts how many scores differ.  The rate at which a judge scores the
same text differently twice is measured from the stored scores: the 200 gated
narratives were judged once in the accuracy table and once as the gated arm of the
positive-control table, in separate sessions (retest_rate).  The gate refuses
when more rows differ than a one-sided binomial test at that rate allows (5%).

Tables (--table):
  accuracy          pipeline narratives               results/accuracy
  baselines         zero-shot answers and retrieval   results/baselines
  positive_control  both arms, one session            results/positive_control

Usage:
  python judge_replay_gate.py --judge claude|qwen|llama --table baselines
         [--n 20] [--max-differ K] [--model NAME] [--out report.json]
  python judge_replay_gate.py --self-check
Keys and hosts as in positive_control/run_multi_judge.py (ANTHROPIC_API_KEY,
QWEN_HOST, LLAMA_HOST).  The report stores the model name each response
returned.

Exit 0: within the measured test-retest; the gaps may be filled.
Exit 1: drift, or a row the judge could not score; do not fill gaps.
"""

import argparse
import json
import math
import random
import statistics
import sys
from datetime import datetime
from pathlib import Path

RESEARCH = Path(__file__).resolve().parents[1]
RESULTS = RESEARCH / "results"
INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
SEED = 42


def read_jsonl(path: Path) -> dict:
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def scored_rows(table: str, judge: str) -> list:
    """(incident, field, text, stored score) for every row the judge really scored."""
    col = judge
    if table == "accuracy":
        text = read_jsonl(RESULTS / "accuracy" / "predictions.jsonl")
        scores = read_jsonl(RESULTS / "accuracy" / "judgments.jsonl")
        rows = [(i, "narrative", text[i]["narrative"], s.get(col)) for i, s in scores.items()]
    elif table == "baselines":
        text = read_jsonl(RESULTS / "baselines" / "generations.jsonl")
        scores = read_jsonl(RESULTS / "baselines" / f"judged_{col}.jsonl")
        rows = [(i, f, text[i]["rag_pred" if f == "rag" else f], s.get(f))
                for i, s in scores.items() for f in ("rag", "zero_claude", "zero_llama", "zero_qwen")]
    else:
        d = RESULTS / "positive_control"
        text = {"leaky": read_jsonl(d / "predictions.jsonl"),
                "gated": read_jsonl(RESULTS / "accuracy" / "predictions.jsonl")}
        scores = read_jsonl(d / "multi_judge" / f"judged_{judge}.jsonl")
        rows = [(i, arm, text[arm][i]["narrative"], s.get(arm))
                for i, s in scores.items() for arm in ("leaky", "gated")]
    # A text under five characters gets 0.0 without a call: it tests nothing.
    return sorted(r for r in rows if r[3] is not None and r[2] and len(r[2].strip()) >= 5)


def retest_rate(judge: str) -> float:
    """Share of the 200 gated narratives that the judge scored differently in its two sessions."""
    col = judge
    first = read_jsonl(RESULTS / "accuracy" / "judgments.jsonl")
    second = read_jsonl(RESULTS / "positive_control" / "multi_judge" / f"judged_{judge}.jsonl")
    pairs = [(first[i][col], s["gated"]) for i, s in second.items()
             if i in first and first[i].get(col) is not None and s.get("gated") is not None]
    return sum(round(a, 3) != round(b, 3) for a, b in pairs) / len(pairs)


def allowed(n: int, rate: float, alpha: float = 0.05) -> int:
    """Largest number of differing rows a one-sided binomial test at the measured rate does not reject."""
    tail = 1.0                                        # P(X >= k)
    for k in range(n + 1):
        if tail < alpha:
            return k - 1
        tail -= math.comb(n, k) * rate ** k * (1 - rate) ** (n - k)
    return n


def verdict(pairs: list, max_differ: int) -> dict:
    """pairs: (stored score, new score or None)."""
    scored = [(a, b) for a, b in pairs if b is not None]
    differ = sum(round(a, 3) != round(b, 3) for a, b in scored)
    return {"n": len(pairs), "unscored": len(pairs) - len(scored), "differ": differ, "max_differ": max_differ,
            "mean_abs_difference": round(statistics.mean(abs(b - a) for a, b in scored), 4) if scored else None,
            "mean_new_minus_stored": round(statistics.mean(b - a for a, b in scored), 4) if scored else None,
            "ok": len(scored) == len(pairs) and differ <= max_differ}


def self_check():
    assert allowed(20, 4 / 50) == 4 and allowed(50, 4 / 50) >= 4 and allowed(20, 0.01) == 1
    same = [(0.3, 0.3)] * 20
    assert verdict(same, 4)["ok"]
    assert verdict(same[:16] + [(0.3, 0.4)] * 4, 4)["ok"]                 # 4 of 20: the measured wobble
    assert not verdict(same[:15] + [(0.3, 0.4)] * 5, 4)["ok"]             # 5 of 20: drift
    assert not verdict(same[:19] + [(0.3, None)], 4)["ok"]                # a row the judge could not score
    print("self-check passed")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", choices=["claude", "qwen", "llama"])
    ap.add_argument("--table", choices=["accuracy", "baselines", "positive_control"])
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--max-differ", type=int, help="default: the binomial cutoff for --n at the judge's measured retest rate")
    ap.add_argument("--model", help="judge model name to send, for example a dated snapshot")
    ap.add_argument("--out", type=Path, help="also write the report to this file")
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    if args.self_check:
        return self_check()
    if not (args.judge and args.table):
        ap.error("--judge and --table are required")

    sys.path.insert(0, str(RESEARCH / "experiments" / "positive_control"))
    from run_multi_judge import make_judge  # accuracy's prompt and parsing, same hosts
    judge = make_judge(args.judge)
    if args.model:
        judge.judge_config = {**judge.judge_config, "model": args.model}
    returned = set()

    rows = scored_rows(args.table, args.judge)
    sample = random.Random(SEED).sample(rows, min(args.n, len(rows)))
    judged = []
    for i, field, text, stored in sample:
        truth = json.loads((INCIDENT_DIR / i / "ground_truth.json").read_text())["root_cause"]
        new = judge.score(text, truth)
        returned.add(judge.last_model)
        judged.append({"id": i, "field": field, "stored": stored, "new": new})
        print(f"{i} {field}: stored={stored} new={new}", flush=True)

    rate = retest_rate(args.judge)
    max_differ = args.max_differ if args.max_differ is not None else allowed(len(judged), rate)
    report = {"judge": args.judge, "retest_rate": round(rate, 3), "model_sent": judge.judge_config["model"],
              "models_returned": sorted(str(m) for m in returned), "table": args.table,
              "date": datetime.now().isoformat(timespec="seconds"), "seed": SEED,
              **verdict([(r["stored"], r["new"]) for r in judged], max_differ), "rows": judged}
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text + "\n")
    print(text)
    print("GATE PASSED: within the measured test-retest" if report["ok"]
          else "GATE REFUSED: the judge differs from its stored scores; do not fill gaps")
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
