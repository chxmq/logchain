#!/usr/bin/env python3
"""
Meaning check: does a log state its cause in other words?

E counts words, so it misses a cause that is stated in other words.  Here Claude Haiku 5.5
reads one log and one documented cause, says whether a line of the log states that cause in
any words (YES, PARTLY or NO), and copies the line.  A copied line that is not in the log
does not count.  PLAN.md, written before the run, says how each outcome is read.

  leaky, same_generator, gated  the 200 synthetic incidents, each log with its own cause
  real                          the 50 real logs, each with its own cause
  other_cause                   the 200 gated logs, each with the cause of another incident of
                                the same category: how often the check finds a leak that is not there

Steps (outputs in results/meaning_check/, or under RESULTS_DIR):
  check  checked_claude.jsonl  one row per call; needs ANTHROPIC_API_KEY; resumes
  agg    meaning_check.json    shares, the false-alarm control, and the gap without flagged logs

Usage:
  python run_experiment.py --phase check|agg
  python run_experiment.py --self-check
"""

import argparse
import json
import os
import random
import re
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

RESEARCH = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RESEARCH / "tools"))
from check_log_leakage import leakage_ratio  # noqa: E402

INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
STORED = RESEARCH / "results"
OUT = Path(os.environ.get("RESULTS_DIR", STORED)) / "meaning_check"
MODEL = "claude-haiku-5-5"
JUDGES = ("claude", "llama", "qwen")
GATE = 0.35
SEED = 42
BOOT_N = 10_000
PROMPT = """You check whether a log gives away the documented root cause of an incident.

Documented root cause:
{cause}

Log:
{logs}

Does any line of the log state this root cause, in the same words or in other words? A line that shows only a symptom or an effect (an error, a timeout, a failed check, a restart) does not state the cause, even if the cause explains it.
YES: a line states the cause. A reader who knows nothing else would learn the cause from that line.
PARTLY: a line states one part of the cause, but not enough to know it.
NO: no line states any part of it.

Answer in exactly two lines:
VERDICT: YES, PARTLY or NO
QUOTE: the one line of the log that states it best, copied exactly, or NONE"""


def read_rows(path: Path) -> list:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def other_incident(category: dict) -> dict:
    """incident -> the next incident of the same category (the next of all when it is alone there)."""
    groups = defaultdict(list)
    for i in sorted(category):
        groups[category[i]].append(i)
    out = {}
    for group in groups.values():
        pool = group if len(group) > 1 else sorted(category)
        for i in group:
            out[i] = pool[(pool.index(i) + 1) % len(pool)]
    return out


def tasks() -> list:
    """(arm, incident, incident whose cause is shown, log text) of all 850 calls."""
    truth = {d.name: json.loads((d / "ground_truth.json").read_text()) for d in sorted(INCIDENT_DIR.glob("incident_*"))}
    synthetic = [i for i in truth if not truth[i].get("logs_available")]
    real = [i for i in truth if truth[i].get("logs_available")]
    assert (len(synthetic), len(real)) == (200, 50), (len(synthetic), len(real))
    other = other_incident({i: truth[i]["category"] for i in synthetic})
    gated = {i: (INCIDENT_DIR / i / "logs.txt").read_text() for i in truth}
    out = []
    for i in synthetic:
        out += [("leaky", i, i, (INCIDENT_DIR / i / "logs_leaky.txt").read_text()),
                ("same_generator", i, i, (STORED / "same_generator" / "logs" / f"{i}.txt").read_text()),
                ("gated", i, i, gated[i]), ("other_cause", i, other[i], gated[i])]
    out += [("real", i, i, gated[i]) for i in real]
    return [(arm, i, j, logs, truth[j]["root_cause"]) for arm, i, j, logs in out]


def flat(text: str) -> str:
    return " ".join(text.split())


def read_answer(text: str, logs: str):
    """(verdict, quote, is the quote in the log), or None when the answer has no verdict."""
    verdict = re.search(r"VERDICT:\s*\**\s*(YES|PARTLY|NO)\b", text, re.I)
    if not verdict:
        return None
    quote = re.search(r"QUOTE:\s*(.+)", text)
    quote = flat(quote.group(1)).strip("\"'`* ") if quote else ""
    return verdict.group(1).upper(), quote, len(quote) >= 10 and quote in flat(logs)


def ask(client, task) -> dict:
    arm, i, j, logs, cause = task
    best, used = None, [0, 0]
    for attempt in range(1, 4):                       # an unreadable answer, or a YES or PARTLY without a real line, is asked again
        r = client.messages.create(model=MODEL, max_tokens=400, thinking={"type": "disabled"}, output_config={"effort": "low"},
                                   messages=[{"role": "user", "content": PROMPT.format(cause=cause, logs=logs)}])
        used = [used[0] + r.usage.input_tokens, used[1] + r.usage.output_tokens]
        answer = read_answer("".join(b.text for b in r.content if b.type == "text"), logs)
        best = answer or best
        if answer and (answer[0] == "NO" or answer[2]):
            break
    if best is None:
        raise RuntimeError(f"{arm}/{i}: no readable answer in {attempt} attempts")
    return {"arm": arm, "id": i, "cause_of": j, "verdict": best[0], "quote": best[1], "quote_in_log": best[2],
            "attempts": attempt, "model": r.model, "tokens": used}


def phase_check():
    import anthropic
    client = anthropic.Anthropic(max_retries=5)
    out = OUT / "checked_claude.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["arm"], r["id"]) for r in read_rows(out)}
    todo = [t for t in tasks() if t[:2] not in done]
    random.Random(SEED).shuffle(todo)
    failed = 0
    with open(out, "a") as fh, ThreadPoolExecutor(8) as pool:
        for task, job in [(t, pool.submit(ask, client, t)) for t in todo]:
            try:
                fh.write(json.dumps(job.result()) + "\n")
                fh.flush()
            except (anthropic.APIError, RuntimeError) as e:
                failed += 1
                print(f"{task[0]}/{task[1]}: {type(e).__name__}: {str(e)[:160]}", flush=True)
    rows = read_rows(out)
    print(f"{len(rows)} of 850 stored, {failed} failed; tokens in and out: {sum(r['tokens'][0] for r in rows)}, {sum(r['tokens'][1] for r in rows)}")
    sys.exit(1 if failed else 0)


def interval(x) -> list:
    return [round(float(v), 4) for v in np.percentile(x, [2.5, 97.5])]


def mean_ci(x) -> dict:
    x = np.asarray(x, float)
    idx = np.random.default_rng(SEED).integers(0, len(x), (BOOT_N, len(x)))
    return {"mean": round(float(x.mean()), 4), "ci95": interval(x[idx].mean(1))}


def analyse(rows: list, E: dict, scores: dict) -> dict:
    """rows: the calls; E: (arm, incident) -> E of the log shown; scores: judge -> incident -> {leaky, gated}."""
    v = {(r["arm"], r["id"]): r["verdict"] if r["verdict"] == "NO" or r["quote_in_log"] else "UNSUPPORTED" for r in rows}
    ids = lambda arm: sorted(i for a, i in v if a == arm)
    hit = lambda arm, i, partly: v[arm, i] == "YES" or (partly and v[arm, i] == "PARTLY")
    out = {"n_calls": len(rows), "arms": {}}
    for arm in ("leaky", "same_generator", "gated", "real", "other_cause"):
        low = [i for i in ids(arm) if E[arm, i] <= GATE]
        out["arms"][arm] = {"n": len(ids(arm)), "counts": {k: sum(v[arm, i] == k for i in ids(arm)) for k in ("YES", "PARTLY", "NO", "UNSUPPORTED")},
                            "yes": mean_ci([hit(arm, i, False) for i in ids(arm)]), "yes_or_partly": mean_ci([hit(arm, i, True) for i in ids(arm)]),
                            "n_with_E_at_most_gate": len(low), "yes_with_E_at_most_gate": sum(hit(arm, i, False) for i in low)}
    syn = ids("gated")
    for name, partly in (("yes", False), ("yes_or_partly", True)):
        out[f"gated_minus_other_cause_{name}"] = mean_ci([int(hit("gated", i, partly)) - int(hit("other_cause", i, partly)) for i in syn])
        kept, flagged = [i for i in syn if not hit("gated", i, partly)], [i for i in syn if hit("gated", i, partly)]
        out[f"gap_without_gated_{name}"] = {"n_kept": len(kept), "judges": {}}
        for j in scores:
            s = scores[j]
            row = {"gap": mean_ci([s[i]["leaky"] - s[i]["gated"] for i in kept]), "gap_all": mean_ci([s[i]["leaky"] - s[i]["gated"] for i in syn]),
                   "ratio": round(sum(s[i]["leaky"] for i in kept) / sum(s[i]["gated"] for i in kept), 4),
                   "gated_score_kept": round(float(np.mean([s[i]["gated"] for i in kept])), 4)}
            row["gated_score_flagged"] = round(float(np.mean([s[i]["gated"] for i in flagged])), 4) if flagged else None
            out[f"gap_without_gated_{name}"]["judges"][j] = row
    out["sensitive_enough"] = out["arms"]["leaky"]["yes"]["mean"] >= 0.5
    return out


def phase_agg():
    rows, want = read_rows(OUT / "checked_claude.jsonl"), tasks()
    if {(r["arm"], r["id"]) for r in rows} != {t[:2] for t in want} or len(rows) != len(want):
        raise SystemExit(f"{len(rows)} of {len(want)} calls are stored: run --phase check again")
    E = {(arm, i): leakage_ratio(cause, logs) for arm, i, _, logs, cause in want}
    scores = {j: {r["id"]: r for r in read_rows(STORED / "positive_control" / "multi_judge" / f"judged_{j}.jsonl")} for j in JUDGES}
    out = {"model": sorted({r["model"] for r in rows}), "gate": GATE, **analyse(rows, E, scores)}
    (OUT / "meaning_check.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


def self_check():
    log = "2024-01-01 ERROR db: all connections are in use\n2024-01-01 INFO api:  slow"
    assert read_answer("VERDICT: YES\nQUOTE: 2024-01-01 ERROR db: all connections are in use", log) == ("YES", "2024-01-01 ERROR db: all connections are in use", True)
    assert read_answer("VERDICT: YES\nQUOTE: the pool was exhausted", log)[2] is False
    assert read_answer("VERDICT: NO\nQUOTE: NONE", log)[0] == "NO" and read_answer("I cannot say", log) is None
    assert other_incident({"a": "x", "b": "x", "c": "y"}) == {"a": "b", "b": "a", "c": "a"}
    t = tasks()
    assert len(t) == 850 and all((i == j) == (arm != "other_cause") for arm, i, j, _, _ in t)
    rows = [{"arm": a, "id": i, "verdict": "YES" if a == "leaky" else "NO", "quote_in_log": True} for a, i, *_ in t]
    s = {"claude": {i: {"leaky": .5, "gated": .1} for a, i, *_ in t}}
    out = analyse(rows, {x[:2]: 0.0 for x in t}, s)
    assert out["arms"]["leaky"]["yes"]["mean"] == 1 and out["gated_minus_other_cause_yes"]["ci95"] == [0, 0] and out["sensitive_enough"]
    assert out["gap_without_gated_yes"]["n_kept"] == 200 and abs(out["gap_without_gated_yes"]["judges"]["claude"]["gap"]["mean"] - .4) < 1e-9
    print("self-check passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--phase", choices=["check", "agg"])
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    if args.self_check or not args.phase:
        self_check()
    else:
        {"check": phase_check, "agg": phase_agg}[args.phase]()
