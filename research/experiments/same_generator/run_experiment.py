#!/usr/bin/env python3
"""
Same-generator control: answer-conditioned logs from the gated arm's generator.

The leaky logs of the positive control were written by llama3.2:3b from a short
prompt; the gated logs by qwen2.5-coder:32b from a long one.  The two arms
therefore differ in generator and format as well as in whether the cause was
hidden.  This control writes a third set of logs for the same 200 synthetic
incidents with the gated arm's generator, prompt, temperature, attempts,
format validators and post-processing, changing one thing: every explicit
instruction to hide the cause is deleted from the prompt (build_prompt) and the
two leakage checks are dropped from the gate (format_failures).  The cause
stays in the prompt.

The prompt is derived from regenerate_symptom_logs.build_prompt at run time,
not copied, so the two cannot drift apart; --dry-run prints it with a diff.

Steps (each resumable; outputs in results/same_generator/, or under
RESULTS_DIR; never in the incident data):
  gen       same-generator logs, 200 incidents      GEN_HOST     (qwen2.5-coder:32b)
  narratives and judging are shared with the positive control, so that the two
  controls are written by one pipeline job each and judged in one session:
            tools/write_narratives.py --set same_generator       (llama3.2:3b)
            tools/judge_tables.py --table positive_control --judge claude|qwen|llama
  agg       paired statistics -> same_generator.json

Usage:
  python run_experiment.py --dry-run [--only incident_001]   # prints the prompt; no model call
  GEN_HOST=https://...modal.run python run_experiment.py --phase gen
  python run_experiment.py --phase agg
"""

import argparse
import difflib
import hashlib
import json
import os
import random
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
sys.path.insert(0, str(RESEARCH / "tools"))
import regenerate_symptom_logs as gated  # noqa: E402  the gated arm's generator: prompt, model, temperature, attempts
from check_log_leakage import leakage_ratio, validate_candidate  # noqa: E402
from fix_log_artifacts import parse_ts, remap_ids, shift_timestamps  # noqa: E402

INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
OUT = RESULTS / "same_generator"
LOG_DIR = OUT / "logs"
JUDGED = RESULTS / "positive_control" / "multi_judge"    # the session every arm is judged in
SEED = 42
BOOT_N = 10_000
ARMS = ("same_generator", "gated")

# The gated prompt wraps the cause in an instruction to hide it; this control gives it a plain label.
FIRST_SENTENCE = ("You are generating realistic production log lines for an incident\n"
                  "that operators have NOT yet diagnosed.\n\n")
HIDE_HEAD = FIRST_SENTENCE + ("CONFIDENTIAL DIAGNOSIS (for your context only — it must NOT appear in the\n"
                              "logs in any form): ")
OPEN_HEAD = FIRST_SENTENCE + "Diagnosis: "
RULES_MARK = "\n\nSTRICT RULES:\n"
HIDING_RULES = ("2. NEVER state", "3. Do NOT use any of these words", "4. Never write phrases")


def build_prompt(gt: dict, postmortem: str) -> str:
    """The gated prompt with every explicit instruction to hide the cause deleted.

    Deleted: the confidentiality wrapper around the diagnosis (the label
    "Diagnosis:" takes its place), the word "only" in rule 1, rules 2 to 4, and
    the retry hint (every attempt sends this same prompt).  Rules 5 to 8 become
    2 to 5.  Kept: the opening sentence, "that operators have NOT yet diagnosed"
    included, and "Background (do not quote from it)".  Fails loudly if the
    gated template changes.
    """
    text = gated.build_prompt(gt, postmortem, 0)
    assert text.startswith(HIDE_HEAD), "the gated template changed: update HIDE_HEAD"
    # rsplit: the rules follow the incident's own text, which must not be touched.
    head, rules = (OPEN_HEAD + text[len(HIDE_HEAD):]).rsplit(RULES_MARK, 1)
    items = re.split(r"\n(?=\d\. )", rules)             # one string per numbered rule
    assert len(items) == 8 and all(items[k].startswith(p) for k, p in zip((1, 2, 3), HIDING_RULES)), \
        "the gated rules changed: update HIDING_RULES"
    first = items[0].replace("showing only OBSERVABLE", "showing OBSERVABLE")
    assert first != items[0], "rule 1 changed: update the edit"
    kept = [re.sub(r"^\d", str(n), item, count=1) for n, item in enumerate([first] + items[4:], 1)]
    return head + RULES_MARK + "\n".join(kept)


def format_failures(root_cause: str, logs: str) -> list:
    """The gated arm's gate without its two leakage checks (word overlap, banned phrases)."""
    reasons = validate_candidate(root_cause, logs, max_ratio=1.0, min_lines=gated.CONFIG["min_lines"],
                                 require_correlation=True)[1]
    return [r for r in reasons if not r.startswith("banned phrases")]


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def incident(i: str) -> dict:
    d = INCIDENT_DIR / i
    return {"gt": json.loads((d / "ground_truth.json").read_text()),
            "postmortem": (d / "postmortem.md").read_text() if (d / "postmortem.md").exists() else "",
            "gated_logs": (d / "logs.txt").read_text()}


def synthetic_ids() -> list:
    ids = sorted(d.name for d in INCIDENT_DIR.glob("incident_*")
                 if not json.loads((d / "ground_truth.json").read_text()).get("logs_available"))
    assert len(ids) == 200, f"expected the 200 synthetic incidents, found {len(ids)}"
    return ids


def phase_gen():
    import ollama
    host = os.environ.get("GEN_HOST")
    if not host:
        raise SystemExit(f"set GEN_HOST to the Ollama endpoint serving {gated.CONFIG['model']}")
    headers = None
    if os.environ.get("MODAL_KEY") and os.environ.get("MODAL_SECRET"):
        headers = {"Modal-Key": os.environ["MODAL_KEY"], "Modal-Secret": os.environ["MODAL_SECRET"]}
    client = ollama.Client(host=host, timeout=900, headers=headers)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    report = OUT / "generation.jsonl"
    done = read_jsonl(report)
    with open(report, "a") as fh:
        for i in synthetic_ids():
            if i in done:
                continue
            inc = incident(i)
            gt = inc["gt"]
            prompt = build_prompt(gt, inc["postmortem"])
            best = None
            for attempt in range(1, gated.CONFIG["attempts"] + 1):
                # Same call as the gated arm: its model, its temperature, the server's context length.
                resp = gated._generate_with_retry(client, gated.CONFIG["model"], prompt)
                cand = gated.strip_fences(resp["response"])
                failures = format_failures(gt["root_cause"], cand)
                if best is None or len(failures) < len(best[1]):
                    best = (cand, failures)
                if not failures:
                    break
            logs, failures = best
            # Same deterministic post-processing as the gated arm (fix_log_artifacts.py).
            logs, _ = remap_ids(i, logs)
            target = parse_ts(str(gt.get("root_cause_timestamp", "")))
            if target:
                logs, _ = shift_timestamps(logs, target)
            (LOG_DIR / f"{i}.txt").write_text(logs + "\n")
            rec = {"id": i, "status": "accepted" if not failures else "needs_review", "attempts": attempt,
                   "model": resp.get("model"), "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
                   "E_same_generator": round(leakage_ratio(gt["root_cause"], logs), 4),
                   "E_gated": round(leakage_ratio(gt["root_cause"], inc["gated_logs"]), 4),
                   "reasons": failures}
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"{i}: {rec['status']} after {attempt}, E same-generator={rec['E_same_generator']} "
                  f"gated={rec['E_gated']}", flush=True)


def paired(rows: list, a: str, b: str) -> dict:
    """Means of a and b, their difference and ratio, with a percentile bootstrap over incidents."""
    pairs = [(r[a], r[b]) for r in rows if r.get(a) is not None and r.get(b) is not None]
    rng = random.Random(SEED)
    boots = [[rng.choice(pairs) for _ in pairs] for _ in range(BOOT_N)]
    diffs = sorted(statistics.mean(x - y for x, y in s) for s in boots)
    ratios = sorted(statistics.mean(x for x, _ in s) / max(statistics.mean(y for _, y in s), 1e-9) for s in boots)
    lo, hi = int(0.025 * BOOT_N), int(0.975 * BOOT_N)
    ma, mb = statistics.mean(x for x, _ in pairs), statistics.mean(y for _, y in pairs)
    return {"n": len(pairs), f"{a}_mean": round(ma, 4), f"{b}_mean": round(mb, 4),
            "difference": round(ma - mb, 4), "difference_ci95": [round(diffs[lo], 4), round(diffs[hi], 4)],
            "ratio": round(ma / max(mb, 1e-9), 3), "ratio_ci95": [round(ratios[lo], 3), round(ratios[hi], 3)]}


def phase_agg():
    gen = read_jsonl(OUT / "generation.jsonl")
    report = {"n_generated": len(gen), "generator": gated.CONFIG["model"], "seed": SEED, "bootstrap": BOOT_N,
              "format_gate_pass": sum(r["status"] == "accepted" for r in gen.values()),
              "E": {arm: round(statistics.mean(r[f"E_{arm}"] for r in gen.values()), 4) for arm in ARMS},
              "by_judge": {}}
    for f in sorted(JUDGED.glob("judged_*.jsonl")):
        rows = [r for r in read_jsonl(f).values() if all(r.get(arm) is not None for arm in ARMS)]
        if rows:                              # a judge that has not scored this control yet is left out
            report["by_judge"][f.stem.replace("judged_", "")] = {
                "pipeline": paired(rows, *ARMS),
                "random_line": paired(rows, *(f"random_{arm}" for arm in ARMS))}
    (OUT / "same_generator.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


def dry_run(i: str):
    inc = incident(i)
    prompt = build_prompt(inc["gt"], inc["postmortem"])
    print(f"=== prompt for {i} (model {gated.CONFIG['model']}, temperature {gated.CONFIG['temperature']}, "
          f"up to {gated.CONFIG['attempts']} attempts; nothing is sent) ===\n{prompt}\n")
    print("=== difference from the gated prompt ===")
    print("\n".join(difflib.unified_diff(gated.build_prompt(inc["gt"], inc["postmortem"], 0).splitlines(),
                                         prompt.splitlines(), "gated", "same generator", lineterm="")))


def self_check():
    """Every synthetic incident yields a prompt with the cause and without a hiding instruction."""
    line = "2024-03-01T10:00:00Z [ERROR] api: root cause: caused by misconfiguration confirmed trace_id=req-1"
    assert format_failures("misconfiguration confirmed", "\n".join([line] * 10)) == []      # leak allowed
    assert format_failures("x", line)                                                      # too short: refused
    for i in synthetic_ids():
        inc = incident(i)
        p = build_prompt(inc["gt"], inc["postmortem"])
        rules = p.rsplit(RULES_MARK, 1)[1]
        assert f"Diagnosis: {inc['gt']['root_cause']}" in p and re.findall(r"^\d", rules, re.M) == list("12345")
        assert p.startswith(FIRST_SENTENCE) and "Background (do not quote from it): " in p
        assert not re.search(r"CONFIDENTIAL|NEVER|Do NOT use|only OBSERVABLE", p.split("Diagnosis: ")[0] + rules)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["gen", "agg"])
    ap.add_argument("--dry-run", action="store_true", help="print the prompt for one incident; no model call")
    ap.add_argument("--only", default="incident_001", help="incident printed by --dry-run")
    args = ap.parse_args()
    self_check()
    if args.dry_run:
        return dry_run(args.only)
    OUT.mkdir(parents=True, exist_ok=True)
    if args.phase == "gen":
        phase_gen()
    elif args.phase == "agg":
        phase_agg()
    else:
        ap.error("pass --phase or --dry-run")


if __name__ == "__main__":
    main()
