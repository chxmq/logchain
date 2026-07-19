#!/usr/bin/env python3
"""
Trivial-cheater / partial-input baseline for the leakage finding.

Motivation (design-review request; the RCA analog of Gururangan et al.'s
hypothesis-only NLI baseline): the positive control shows LogChain scores
0.604 on answer-leaking logs vs 0.224 on gated symptom-only logs (2.69x).
A skeptic can object that this only proves *LogChain* exploits the leak.

This experiment removes the pipeline entirely. It runs a set of deliberately
brainless "systems" that do ZERO root-cause reasoning --- they only surface raw
log text --- over the SAME 197 paired incidents and the SAME judge as the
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

Protocol mirrors research/experiments/positive_control/run_experiment.py:
  - identical incident set (ids read from the positive-control checkpoint),
  - each system predicts from logs_leaky.txt (leaky) AND logs.txt (gated),
  - scored by the IDENTICAL judge prompt (gpt-4o-mini, temperature 0), copied
    verbatim from the positive control, with an added fixed seed for
    determinism,
  - per-system: mean judge similarity leaky vs gated, inflation ratio
    (leaky/gated) with a paired bootstrap 95% CI, and n.

Checkpointed and resumable at per-incident granularity. On a persistent
OpenAI auth/quota/429/insufficient_quota error (after ONE brief retry) it
STOPS immediately, saves progress, and reports "KEY EXHAUSTED at N/197".
It never fabricates scores.
"""

import json
import os
import random
import re
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv
from openai import (
    OpenAI,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
    APIStatusError,
)

ROOT = Path(__file__).resolve().parents[3]
ENV_PATH = ROOT / ".env"
INCIDENT_DIR = Path(__file__).resolve().parents[2] / "data" / "real_incidents"
POS_CTRL_CKPT = (Path(__file__).resolve().parents[1]
                 / "positive_control" / "data" / "checkpoint.jsonl")
OUT_DIR = Path(__file__).parent / "data"
SEED = 42
BOOT_N = 10_000

# LogChain positive-control reference numbers (for the comparison table).
LOGCHAIN = {"leaky_mean": 0.6041, "gated_mean": 0.2244, "inflation_ratio": 2.692}

SYSTEMS = ["severity", "content", "random"]


# --------------------------------------------------------------------------- #
# Trivial "systems" --- each does ZERO reasoning; it only surfaces raw text.   #
# --------------------------------------------------------------------------- #
# Priority order exactly as specified in the design brief.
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
# Judge --- prompt/model/params copied VERBATIM from the positive control      #
# (research/experiments/positive_control/run_experiment.py::judge). The only   #
# additions are (a) seed=SEED for determinism and (b) the mandated             #
# key-exhaustion abort, which replaces the positive control's blind 3x retry.  #
# --------------------------------------------------------------------------- #
class KeyExhausted(Exception):
    pass


def _is_exhaustion(exc: Exception) -> bool:
    if isinstance(exc, (AuthenticationError, PermissionDeniedError, RateLimitError)):
        return True
    if isinstance(exc, APIStatusError) and getattr(exc, "status_code", None) in (401, 403, 429):
        return True
    msg = str(exc).lower()
    return any(s in msg for s in
               ("insufficient_quota", "exceeded your current quota", "invalid_api_key",
                "authentication", "rate limit", "too many requests"))


def judge(oc: OpenAI, pred: str, gt: str):
    """Return a 0.0-1.0 similarity. Verbatim positive-control prompt/params.

    Raises KeyExhausted on a persistent auth/quota/429 error (after ONE brief
    retry). Returns None only on a non-exhaustion failure that survives retry.
    """
    if not pred or len(pred.strip()) < 5:
        return 0.0
    prompt = (f"Compare these two root cause descriptions and rate their similarity "
              f"from 0.0 to 1.0.\n\nGround Truth: {gt}\nPrediction: {pred}\n\n"
              f"Respond with ONLY a number between 0.0 and 1.0:")
    for attempt in range(3):
        try:
            r = oc.chat.completions.create(model="gpt-4o-mini",
                                           messages=[{"role": "user", "content": prompt}],
                                           temperature=0.0, max_tokens=10, seed=SEED)
            return max(0.0, min(1.0, float(r.choices[0].message.content.strip())))
        except Exception as e:
            if _is_exhaustion(e):
                print(f"  judge exhaustion-class error: {type(e).__name__}: {e}")
                if attempt == 0:
                    time.sleep(2)  # ONE brief retry
                    continue
                raise KeyExhausted(str(e))
            print(f"  judge attempt {attempt + 1} failed: {e}")
            time.sleep(2)
    return None


# --------------------------------------------------------------------------- #
def load_ids():
    """The SAME incident ids as the positive control, in its checkpoint order."""
    ids = []
    for line in POS_CTRL_CKPT.read_text().splitlines():
        try:
            ids.append(json.loads(line)["id"])
        except (json.JSONDecodeError, KeyError):
            continue
    return ids


def bootstrap_ratio(paired):
    """Paired bootstrap 95% CI on mean(leaky)/mean(gated). Mirrors pos. control."""
    rng = random.Random(SEED)
    ratios = sorted(
        (lambda s: statistics.mean(a for a, _ in s) / max(statistics.mean(b for _, b in s), 1e-9))
        ([rng.choice(paired) for _ in paired]) for _ in range(BOOT_N)
    )
    return [round(ratios[int(0.025 * BOOT_N)], 3), round(ratios[int(0.975 * BOOT_N)], 3)]


def build_report(done):
    report = {"n_incidents": len(done), "judge": "gpt-4o-mini", "seed": SEED,
              "logchain_reference": LOGCHAIN, "systems": {}}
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
    load_dotenv(ENV_PATH)
    if not os.environ.get("OPENAI_API_KEY"):
        print(f"No OPENAI_API_KEY found in {ENV_PATH}")
        sys.exit(1)

    OUT_DIR.mkdir(exist_ok=True)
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
    print(f"Trivial baseline over {len(ids)} incidents x {len(SYSTEMS)} systems "
          f"x 2 arms (leaky/gated). {len(done)} already checkpointed.")

    oc = OpenAI()
    exhausted_at = None

    for i, iid in enumerate(ids, 1):
        if iid in done:
            continue
        d = INCIDENT_DIR / iid
        gt = json.loads((d / "ground_truth.json").read_text())["root_cause"]
        leaky_logs = (d / "logs_leaky.txt").read_text()
        gated_logs = (d / "logs.txt").read_text()

        rec = {"id": iid, "scores": {}, "preds": {}}
        try:
            for sysname in SYSTEMS:
                fn = SYSTEM_FN[sysname]
                p_leaky = fn(leaky_logs, iid)
                p_gated = fn(gated_logs, iid)
                s_leaky = judge(oc, p_leaky, gt)
                s_gated = judge(oc, p_gated, gt)
                rec["scores"][sysname] = {"leaky": s_leaky, "gated": s_gated}
                rec["preds"][sysname] = {"leaky": p_leaky[:160], "gated": p_gated[:160]}
        except KeyExhausted:
            exhausted_at = i
            print(f"\n*** KEY EXHAUSTED at {i - 1}/{len(ids)} "
                  f"(incident {iid} not saved) ***")
            break

        done[iid] = rec
        with open(checkpoint, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        summ = " | ".join(
            f"{s}: L={rec['scores'][s]['leaky']} G={rec['scores'][s]['gated']}"
            for s in SYSTEMS)
        print(f"[{i}/{len(ids)}] {iid}  {summ}")

    report = build_report(done)
    report["completed"] = exhausted_at is None
    if exhausted_at is not None:
        report["key_exhausted_at"] = f"{len(done)}/{len(ids)}"
    (OUT_DIR / "trivial_baseline.json").write_text(json.dumps(report, indent=2))
    print("\n" + json.dumps(report, indent=2))
    if exhausted_at is not None:
        print(f"\nKEY EXHAUSTED at {len(done)}/{len(ids)}")


if __name__ == "__main__":
    main()
