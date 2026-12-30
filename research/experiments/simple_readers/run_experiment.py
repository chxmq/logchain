#!/usr/bin/env python3
"""
Trivial-cheater / partial-input baseline for the leakage finding.

Motivation (the RCA analog of Gururangan et al.'s hypothesis-only NLI
baseline): the positive control shows LogChain scoring far higher on
answer-leaking logs than on gated symptom-only logs. A skeptic can object
that this only proves *LogChain* exploits the leak.

This experiment removes the pipeline entirely. It runs a set of deliberately
brainless "systems" that do ZERO root-cause reasoning --- they only surface raw
log text --- over the SAME 200 paired incidents and the SAME judge as the
positive control. If these trivial readers ALSO inflate on the leaky logs and
collapse on the gated logs, the answer leakage is a property of the DATA, not
of any particular pipeline.

Trivial systems (each does no analysis, only surfacing):
  1. severity  : return, verbatim, the single most-severe log line
                 (priority FATAL > ERROR > CRITICAL > WARN); if none, the
                 longest line. Pure surface heuristic.
  2. content   : return the top-8 most frequent non-stopword content words,
                 space-joined. Bag-of-words, no structure, no reasoning.
  3. random    : return one line chosen at random (seeded). A floor.

Protocol, as in the positive control (tools/write_narratives.py, positive_control/run_multi_judge.py):
  - identical incident set (every incident that has leaky logs: the 200 synthetic ones),
  - each system predicts from logs_leaky.txt (leaky) AND logs.txt (gated),
  - scored by the identical judge prompt and parsing (accuracy's JudgeClient,
    Claude Haiku 5.5, thinking off, low effort),
  - per-system: mean judge similarity leaky vs gated, inflation ratio
    (leaky/gated) with a paired bootstrap 95% CI, and n.

Checkpointed and resumable at per-incident granularity. When a judge call
fails after its retries it STOPS immediately, saves progress, and reports
"STOPPED at N/200"; the incident is not stored and the next run scores it.
It never fabricates scores.

Usage:  python run_experiment.py        (RESULTS_DIR moves the results folder)
SMOKE_TEST=N takes the first N incidents.
"""

import json
import os
import random
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ENV_PATH = ROOT / ".env"
INCIDENT_DIR = Path(__file__).resolve().parents[2] / "data" / "real_incidents"
OUT_DIR = (Path(os.environ["RESULTS_DIR"]) / "simple_readers" if os.environ.get("RESULTS_DIR")
           else Path(__file__).parent / "data")
SEED = 42
BOOT_N = 10_000

SYSTEMS = ["severity", "content", "random"]


# --------------------------------------------------------------------------- #
# Trivial "systems" --- each does ZERO reasoning; it only surfaces raw text.   #
# --------------------------------------------------------------------------- #
SEVERITY_ORDER = ["FATAL", "ERROR", "CRITICAL", "WARN"]


def _lines(logs: str):
    return [ln.strip() for ln in logs.splitlines() if ln.strip()]


def sys_severity(logs: str, incident_id: str) -> str:
    """Most-severe log line (FATAL>ERROR>CRITICAL>WARN), else longest line."""
    lines = _lines(logs)
    if not lines:
        return ""
    up = [ln.upper() for ln in lines]
    for sev in SEVERITY_ORDER:
        for ln, u in zip(lines, up):
            if sev in u:  # substring: "WARN" also matches "WARNING"
                return ln
    return max(lines, key=len)


# Standard English stopwords + log-structural noise (severity levels, the
# trace_id / req id format tokens). These are format markers, not content;
# removing them is standard log preprocessing, not answer tuning.
STOPWORDS = {
    # log-structural noise
    "info", "warn", "warning", "error", "errors", "critical", "fatal",
    "debug", "notice", "trace", "req", "log", "logs", "logger",
    # generic english stopwords
    "the", "and", "for", "are", "but", "not", "you", "all", "any", "can",
    "had", "her", "was", "one", "our", "out", "day", "get", "has", "him",
    "his", "how", "man", "new", "now", "old", "see", "two", "way", "who",
    "boy", "did", "its", "let", "put", "say", "she", "too", "use", "that",
    "this", "with", "from", "they", "have", "were", "been", "them", "then",
    "than", "will", "your", "into", "over", "such", "some", "when", "what",
    "which", "their", "there", "would", "could", "should", "after", "before",
    "while", "being", "does", "each", "more", "most", "only", "other", "same",
    "these", "those", "very", "just", "also", "both", "here", "onto", "upon",
    "about", "above", "below", "under", "again", "once", "off", "per", "via",
    "due", "yet", "nor", "own", "few",
}


def sys_content(logs: str, incident_id: str, k: int = 8) -> str:
    """Top-k most frequent non-stopword content words, space-joined."""
    toks = re.findall(r"[A-Za-z]{3,}", logs.lower())
    counts = Counter(t for t in toks if t not in STOPWORDS)
    return " ".join(w for w, _ in counts.most_common(k))


def sys_random(logs: str, incident_id: str) -> str:
    """One random log line (deterministically seeded per incident). A floor."""
    lines = _lines(logs)
    if not lines:
        return ""
    return random.Random(f"{SEED}-{incident_id}").choice(lines)


SYSTEM_FN = {"severity": sys_severity, "content": sys_content, "random": sys_random}


# --------------------------------------------------------------------------- #
# Judge: the positive control's JudgeClient (prompt, parsing, Claude call), loaded #
# on first use so that importing this file for the three readers needs no keys.   #
# --------------------------------------------------------------------------- #
def make_claude_judge():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "positive_control"))
    from run_multi_judge import make_judge
    return make_judge("claude")


# --------------------------------------------------------------------------- #
def load_ids():
    """Every incident with a leaky and a gated log: the 200 pairs of the positive control."""
    return sorted(d.name for d in INCIDENT_DIR.glob("incident_*") if (d / "logs_leaky.txt").exists())


def bootstrap_ratio(paired):
    """Paired bootstrap 95% CI on mean(leaky)/mean(gated). Mirrors pos. control."""
    rng = random.Random(SEED)
    ratios = sorted(
        (lambda s: statistics.mean(a for a, _ in s) / max(statistics.mean(b for _, b in s), 1e-9))
        ([rng.choice(paired) for _ in paired]) for _ in range(BOOT_N)
    )
    return [round(ratios[int(0.025 * BOOT_N)], 3), round(ratios[int(0.975 * BOOT_N)], 3)]


def logchain_reference():
    """The pipeline's own leaky and gated means from the positive control, same judge, for the comparison."""
    f = Path(os.environ.get("RESULTS_DIR", Path(__file__).resolve().parents[2] / "results")) / "positive_control" / "multi_judge" / "judged_claude.jsonl"
    if not f.exists():
        return None
    rows = [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
    rows = [r for r in rows if r.get("leaky") is not None and r.get("gated") is not None]
    lm = statistics.mean(r["leaky"] for r in rows)
    gm = statistics.mean(r["gated"] for r in rows)
    return {"n": len(rows), "leaky_mean": round(lm, 4), "gated_mean": round(gm, 4),
            "inflation_ratio": round(lm / max(gm, 1e-9), 3)}


def build_report(done, judge_model):
    report = {"n_incidents": len(done), "judge": judge_model, "seed": SEED,
              "logchain_reference": logchain_reference(), "systems": {}}
    for sysname in SYSTEMS:
        paired = [(r["scores"][sysname]["leaky"], r["scores"][sysname]["gated"])
                  for r in done.values()
                  if r["scores"].get(sysname, {}).get("leaky") is not None
                  and r["scores"].get(sysname, {}).get("gated") is not None]
        if not paired:
            continue
        lm = statistics.mean(a for a, _ in paired)
        gm = statistics.mean(b for _, b in paired)
        report["systems"][sysname] = {
            "leaky_mean": round(lm, 4),
            "gated_mean": round(gm, 4),
            "inflation_ratio": round(lm / max(gm, 1e-9), 3),
            "inflation_ratio_ci95": bootstrap_ratio(paired),
            "n": len(paired),
        }
    return report


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    checkpoint = OUT_DIR / "checkpoint.jsonl"
    done = {}
    if checkpoint.exists():
        for line in checkpoint.read_text().splitlines():
            try:
                rec = json.loads(line)
                done[rec["id"]] = rec
            except json.JSONDecodeError:
                continue

    ids = load_ids()
    if os.environ.get("SMOKE_TEST"):
        ids = ids[:int(os.environ["SMOKE_TEST"])]
    print(f"Simple readers over {len(ids)} incidents x {len(SYSTEMS)} systems "
          f"x 2 arms (leaky/gated). {len(done)} already checkpointed.")

    judge = make_claude_judge() if any(i not in done for i in ids) else None
    stopped_at = None

    for i, iid in enumerate(ids, 1):
        if iid in done:
            continue
        d = INCIDENT_DIR / iid
        gt = json.loads((d / "ground_truth.json").read_text())["root_cause"]
        leaky_logs = (d / "logs_leaky.txt").read_text()
        gated_logs = (d / "logs.txt").read_text()

        rec = {"id": iid, "scores": {}, "preds": {}}
        for sysname in SYSTEMS:
            fn = SYSTEM_FN[sysname]
            p_leaky = fn(leaky_logs, iid)
            p_gated = fn(gated_logs, iid)
            rec["scores"][sysname] = {"leaky": judge.score(p_leaky, gt), "gated": judge.score(p_gated, gt)}
            rec["preds"][sysname] = {"leaky": p_leaky[:160], "gated": p_gated[:160]}
        if any(v is None for s_ in rec["scores"].values() for v in s_.values()):
            stopped_at = i
            print(f"\n*** STOPPED at {i - 1}/{len(ids)}: a judge call failed for {iid}, not saved ***")
            break
        rec["judge_model"] = judge.last_model

        done[iid] = rec
        with open(checkpoint, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        summ = " | ".join(
            f"{s}: L={rec['scores'][s]['leaky']} G={rec['scores'][s]['gated']}"
            for s in SYSTEMS)
        print(f"[{i}/{len(ids)}] {iid}  {summ}")

    models = sorted({r.get("judge_model") for r in done.values() if r.get("judge_model")})
    report = build_report(done, models[0] if len(models) == 1 else models)
    report["completed"] = stopped_at is None and len(done) == len(ids)
    (OUT_DIR / "trivial_baseline.json").write_text(json.dumps(report, indent=2))
    print("\n" + json.dumps(report, indent=2))
    if stopped_at is not None:
        sys.exit(f"STOPPED at {len(done)}/{len(ids)}")


if __name__ == "__main__":
    main()
