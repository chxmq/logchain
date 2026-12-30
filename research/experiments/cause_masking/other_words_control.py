#!/usr/bin/env python3
"""
Masking control: is it the cause's words, or any damage to the log, that lowers the score?

run_experiment.py replaced the cause's words in the 200 leaky logs and the score fell.
Here the same number of OTHER words is replaced in the same logs, and the cause's
words stay.  other_words_plan.md, written before the run, says how each outcome is read.

Steps (outputs in results/cause_masking/, or under RESULTS_DIR):
  mask   logs_masked_other.jsonl         no model is called
  run    predictions_masked_other.jsonl  the pipeline narratives, with tools/write_narratives.py unchanged
  judge  control_judged_<judge>.jsonl    leaky, gated, cause-masked and other-masked narratives, one session per judge
  agg    masking_control.json

Usage: python other_words_control.py --phase mask|run|judge|agg [--judge claude|llama|qwen] [--shard K/N]
       python other_words_control.py --self-check
"""
import argparse
import collections
import json
import os
import random
import re
import statistics
import sys
from pathlib import Path

RESEARCH = Path(__file__).resolve().parents[2]
RELEASED = RESEARCH / "results"
os.environ.setdefault("RESULTS_DIR", str(RELEASED))                  # the shared tools read it when imported
OUT = Path(os.environ["RESULTS_DIR"]) / "cause_masking"
sys.path.insert(0, str(RESEARCH / "tools"))
from write_narratives import load  # noqa: E402
cm = load("experiments/cause_masking/run_experiment.py", "cause_masking_experiment")  # masking, ids, bootstrap
sys.path.remove(str(RESEARCH / "experiments" / "cause_masking"))   # the judge imports accuracy's script of the same name
from check_log_leakage import content_words, leakage_ratio  # noqa: E402

SEED = 42
ARMS = ("leaky", "gated", "masked_words", "masked_other")
JUDGES = ("claude", "llama", "qwen")
LAPTOP_LAST = "incident_055"  # cause_masking ran masked_words on the laptop up to here (51 incidents), then on a GPU server


def related(a: str, b: str) -> bool:
    """Forms of one word, such as 'node' and 'nodes'.  They may carry the answer, so the control leaves them."""
    return a[:5] == b[:5] or a.startswith(b) or b.startswith(a)


def other_words(logs: str, cause: set, rng: random.Random) -> set:
    """Words to mask instead of the cause's: matched one to one on how often they occur, then topped up to the same total."""
    count = collections.Counter(w.lower() for w in re.findall(r"[A-Za-z]{4,}", logs))
    target = sorted((count[w] for w in cause if w in count), reverse=True)
    pool = sorted(w for w in content_words(logs) if w in count and w not in cm.LEVELS and not any(related(w, c) for c in cause))
    rng.shuffle(pool)                                                # ties are broken at random, seeded
    chosen = set()
    for n in target:
        if pool:
            pool.remove(best := min(pool, key=lambda w: abs(count[w] - n)))
            chosen.add(best)
    missing = sum(target) - sum(count[w] for w in chosen)
    while missing > 0 and (fits := [w for w in pool if count[w] <= missing]):
        pool.remove(best := max(fits, key=lambda w: count[w]))
        chosen.add(best)
        missing -= count[best]
    return chosen


def phase_mask():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for i in cm.synthetic_ids():
        truth = json.loads((cm.INCIDENT_DIR / i / "ground_truth.json").read_text())["root_cause"]
        leaky, cause = (cm.INCIDENT_DIR / i / "logs_leaky.txt").read_text(), content_words(truth)
        chosen = other_words(leaky, cause, random.Random(f"{SEED}-{i}"))
        logs, n_other, _ = cm.mask_words(leaky, chosen)
        n_cause = cm.mask_words(leaky, cause)[1]
        assert leakage_ratio(truth, logs) == leakage_ratio(truth, leaky), i      # every cause word is still there
        rows.append({"id": i, "logs": logs, "replaced_cause_arm": n_cause, "replaced_here": n_other, "word_types_here": len(chosen)})
    (OUT / "logs_masked_other.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    a, b = [r["replaced_cause_arm"] for r in rows], [r["replaced_here"] for r in rows]
    summary = {"n": len(rows), "replaced_per_log_cause_arm": statistics.mean(a), "replaced_per_log_here": statistics.mean(b),
               "logs_with_equal_count": sum(x == y for x, y in zip(a, b)), "logs_within_two": sum(abs(x - y) <= 2 for x, y in zip(a, b)),
               "largest_shortfall": max(x - y for x, y in zip(a, b))}
    (OUT / "masking_control_logs.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


def phase_run():
    import write_narratives as wn
    before = next(iter(cm.read_jsonl(RELEASED / "cause_masking/predictions_masked_words.jsonl").values()))["runtime"]
    now = wn.runtime(tuple(m for m in before if m != "ollama"))
    if now != before:
        raise SystemExit(f"the cause-word arm was written by {before}, this server is {now}: the arms would differ in more than the masked words")
    wn.SETS["masked_other"] = ("cause_masking/predictions_masked_other.jsonl", True, wn.masked_logs("other"))
    sys.exit(1 if wn.write_set("masked_other") else 0)


def texts() -> dict:
    src = {"leaky": RELEASED / "positive_control/predictions.jsonl", "gated": RELEASED / "accuracy/predictions.jsonl",
           "masked_words": RELEASED / "cause_masking/predictions_masked_words.jsonl", "masked_other": OUT / "predictions_masked_other.jsonl"}
    pred = {a: cm.read_jsonl(p) for a, p in src.items()}
    made_by = {json.dumps([r["runtime"], r["settings"]], sort_keys=True) for a in ("masked_words", "masked_other") for r in pred[a].values()}
    assert len(made_by) == 1, f"the two masked arms were written under different settings: {made_by}"
    return {a: lambda i, a=a: pred[a][i]["narrative"] for a in ARMS}


def phase_judge(judge: str = "claude", shard: str = "0/1"):
    import judge_tables as jt
    jt.TABLES["masking_control"] = (texts, cm.synthetic_ids, lambda j: OUT / f"control_judged_{j}.jsonl")
    sys.exit(jt.main(["--table", "masking_control", "--judge", judge, "--shard", shard]))


def analyse(s: dict) -> dict:
    """s: arm -> scores in the same incident order."""
    from scipy.stats import wilcoxon
    s = {a: cm.np.asarray(v, float) for a, v in s.items()}
    idx = cm.boot_indices(len(s["leaky"]))
    b = {a: v[idx].mean(1) for a, v in s.items()}
    diff = lambda x, y: {"mean": round(float((s[x] - s[y]).mean()), 4), "ci95": cm.interval(b[x] - b[y])}
    share = lambda x: {"mean": round(float((s["leaky"].mean() - s[x].mean()) / (s["leaky"].mean() - s["gated"].mean())), 4),
                       "ci95": cm.interval((b["leaky"] - b[x]) / (b["leaky"] - b["gated"]))}
    d = (s["masked_other"] - s["masked_words"]).round(6)      # rounded, so that equal differences tie in the test
    out = {"n": len(d), "means": {a: round(float(v.mean()), 4) for a, v in s.items()},
           "primary_other_minus_cause_masked": {**diff("masked_other", "masked_words"), "wilcoxon_p": float(wilcoxon(d).pvalue) if d.any() else 1.0},
           "leaky_minus_other_masked": diff("leaky", "masked_other"), "leaky_minus_cause_masked": diff("leaky", "masked_words"),
           "share_of_gap_removed_cause_words": share("masked_words"), "share_of_gap_removed_other_words": share("masked_other")}
    lo, cause, other = out["primary_other_minus_cause_masked"]["ci95"][0], out["share_of_gap_removed_cause_words"]["mean"], out["share_of_gap_removed_other_words"]["mean"]
    out["reading"] = ("not separable from damage" if lo <= 0 else "mostly the cause's words" if other < cause / 2 else "both")
    return out


def phase_agg():
    ids = cm.synthetic_ids()
    laptop = [i for i in ids if i <= LAPTOP_LAST]
    assert len(laptop) == 51, len(laptop)
    level = {i for i, r in cm.read_jsonl(RELEASED / "cause_masking/logs_masked_words.jsonl").items() if r["level_words_replaced"]}
    out = {"by_judge": {}}
    for j in JUDGES:
        path = OUT / f"control_judged_{j}.jsonl"
        if not path.exists():
            print(f"{j}: no scores, left out")
            continue
        judged = cm.read_jsonl(path)
        gaps = [f"{i}/{a}" for i in ids for a in ARMS if judged.get(i, {}).get(a) is None]
        if gaps:
            raise SystemExit(f"{j}: {len(gaps)} texts are unscored, for example {gaps[:3]}: run --phase judge --judge {j} again")
        out["by_judge"][j] = {**analyse({a: [judged[i][a] for i in ids] for a in ARMS}),
                              "same_machine_only": analyse({a: [judged[i][a] for i in laptop] for a in ARMS}),
                              "no_level_word_masked": analyse({a: [judged[i][a] for i in ids if i not in level] for a in ARMS})}
    if not out["by_judge"]:
        raise SystemExit("no judge has scored the answers: run --phase judge first")
    (OUT / "masking_control.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


def self_check():
    logs = "ERROR api: deadlock on replica seven\nINFO api: replicas slow, deadlock again\nINFO cache: timeout, retry later\n"
    picked = other_words(logs, {"deadlock", "replicas"}, random.Random(1))
    n = cm.mask_words(logs, picked)[1]
    assert n == 3 and not picked & {"deadlock", "replica", "replicas", "error", "info"}, (n, picked)
    n = 200
    same = analyse({"leaky": [.5 + (i % 2) * .1 for i in range(n)], "gated": [.1] * n, "masked_words": [.2 + (i % 2) * .1 for i in range(n)], "masked_other": [.2 + ((i + 1) % 2) * .1 for i in range(n)]})
    words = analyse({"leaky": [.5 + (i % 2) * .1 for i in range(n)], "gated": [.1] * n, "masked_words": [.2] * n, "masked_other": [.5] * n})
    assert same["reading"] == "not separable from damage" and words["reading"] == "mostly the cause's words", (same, words)
    print("self-check passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--phase", choices=["mask", "run", "judge", "agg"])
    ap.add_argument("--judge", choices=JUDGES, default="claude")
    ap.add_argument("--shard", default="0/1", help="judge only: every N-th incident, so that N copies can share a server")
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    if args.self_check or not args.phase:
        self_check()
    if args.phase == "judge":
        phase_judge(args.judge, args.shard)
    elif args.phase:
        {"mask": phase_mask, "run": phase_run, "agg": phase_agg}[args.phase]()
