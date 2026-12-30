#!/usr/bin/env python3
"""
Withheld-cause control: does instructed withholding leave residual leakage?

The gated logs were written by a generator that SAW the confidential
diagnosis and was instructed not to state it.  This control regenerates the
logs of 50 randomly sampled synthetic incidents (seed 42) with the same
generator, rules, leakage gate, and deterministic post-processing, but from a
context that never contains the cause (symptom_context.py): no diagnosis, no
category, no forbidden-word list (the list itself names the cause), and
retries re-roll without the "your previous attempt revealed the diagnosis"
hint.  Both arms then go through the identical LogChain pipeline and every
judge family in one session.

The released narratives.jsonl was made in one session of September 2026, before
the parser's token cap, and its Ollama version was not stored.  In the withheld
arm of incident_168 one parser call lost its connection and the parser's fallback
handled that batch; without this incident the three judges' differences move by
at most 0.005.

Reading the result: the gated arm also received MORE legitimate symptom
context (the postmortem excerpt), the category, and a stricter instruction on a
retry.  The paired difference mixes these with any leakage left by having seen
the cause, so it does not measure that leakage.

Phases (each resumable; outputs in results/withheld_cause/):
  gen       generate withheld-cause logs           GEN_HOST     (qwen2.5-coder:32b)
  pipeline  LogChain narratives for both arms      OLLAMA_HOST  (llama3.2:3b)
  judge     score both arms, interleaved           --judge claude|qwen|llama
  agg       paired statistics -> withheld_cause.json

Usage:
  GEN_HOST=https://...modal.run python run_experiment.py --phase gen
  OLLAMA_HOST=http://localhost:11434 python run_experiment.py --phase pipeline
  python run_experiment.py --phase judge --judge claude
  python run_experiment.py --phase agg
"""

import argparse
import hashlib
import json
import os
import random
import re
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
sys.path.insert(0, str(RESEARCH / "tools"))
sys.path.insert(0, str(HERE))
from check_log_leakage import leakage_ratio, validate_candidate  # noqa: E402
from fix_log_artifacts import parse_ts, remap_ids, shift_timestamps  # noqa: E402
from symptom_context import withheld_context  # noqa: E402

INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
OUT = RESEARCH / "results" / "withheld_cause"
LOG_DIR = OUT / "logs"
SEED = 42
N_SAMPLE = 50
GEN = {"model": "qwen2.5-coder:32b", "temperature": 0.7, "attempts": 6,
       "max_leakage_ratio": 0.35, "min_lines": 10}


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def sample_ids() -> list:
    synthetic = sorted(d.name for d in INCIDENT_DIR.glob("incident_*")
                       if not json.loads((d / "ground_truth.json").read_text()).get("logs_available"))
    return sorted(random.Random(SEED).sample(synthetic, N_SAMPLE))


def incident(i: str) -> dict:
    d = INCIDENT_DIR / i
    return {"gt": json.loads((d / "ground_truth.json").read_text()),
            "meta": json.loads((d / "metadata.json").read_text()),
            "postmortem": (d / "postmortem.md").read_text() if (d / "postmortem.md").exists() else "",
            "gated_logs": (d / "logs.txt").read_text()}


def build_prompt(inc_id: str, ctx: dict, start_ts: str) -> str:
    """regenerate_symptom_logs.build_prompt with every cause-bearing input removed."""
    example_id = f"req-{hashlib.sha256(inc_id.encode()).hexdigest()[:4]}"
    background = ctx["header"] + (f"\nReported impact: {ctx['symptoms']}" if ctx["symptoms"] else "")
    return f"""You are generating realistic production log lines for an incident
that operators have NOT yet diagnosed.

Background (do not quote from it): {background}

STRICT RULES:
1. Write 15-25 log lines showing only OBSERVABLE SYMPTOMS: error codes,
   timeouts, retries, queue depths, latency numbers, HTTP status codes,
   health-check failures, alerts firing.
2. No log line may explain WHY anything is failing.
3. Never write phrases like "root cause", "caused by", "due to",
   "detected misconfiguration", or anything that announces a conclusion.
4. Format every line as: ISO-8601 timestamp [LEVEL] service-name: message trace_id=<id>
   Use realistic service names for this technology stack. Mix INFO, WARN,
   ERROR, and CRITICAL levels as the incident escalates.
5. Correlation keys: lines that belong to the same request flow MUST share
   the same trace_id (e.g. trace_id={example_id}). Use 2-4 distinct trace_ids
   across the incident so failures form connected chains, and keep
   service-name consistent for lines from the same component.
6. Timestamps start near {start_ts} and advance over several minutes.
7. Output ONLY log lines — no markdown, no commentary."""


def strip_fences(text: str) -> str:
    kept = [l for l in text.strip().splitlines() if re.match(r"^\s*\d{4}-\d{2}-\d{2}", l)]
    return "\n".join(kept).strip()


def phase_gen():
    import ollama
    host = os.environ.get("GEN_HOST")
    if not host:
        raise SystemExit("set GEN_HOST to the Ollama endpoint serving qwen2.5-coder:32b")
    client = ollama.Client(host=host, timeout=900)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    report_path = OUT / "generation.jsonl"
    done = read_jsonl(report_path)
    with open(report_path, "a") as fh:
        for i in sample_ids():
            if i in done:
                continue
            inc = incident(i)
            gt = inc["gt"]
            ctx = withheld_context(inc["meta"], inc["postmortem"], gt["root_cause"])
            start = gt.get("root_cause_timestamp") or "2024-03-01T10:00:00Z"
            prompt = build_prompt(i, ctx, start)
            best = None
            for attempt in range(GEN["attempts"]):
                for retry in range(4):
                    try:
                        resp = client.generate(model=GEN["model"], prompt=prompt,
                                               options={"temperature": GEN["temperature"]})
                        break
                    except Exception as e:
                        if retry == 3:
                            raise
                        print(f"  transient error ({e}); retrying", flush=True)
                        time.sleep(15 * (retry + 1))
                cand = strip_fences(resp.response)
                ok, reasons = validate_candidate(gt["root_cause"], cand, max_ratio=GEN["max_leakage_ratio"],
                                                 min_lines=GEN["min_lines"], require_correlation=True)
                ratio = leakage_ratio(gt["root_cause"], cand)
                if best is None or (ok, -ratio) > (best[0], -best[1]):
                    best = (ok, ratio, cand, reasons, attempt + 1)
                if ok:
                    break
            ok, ratio, logs, reasons, attempts = best
            # Same deterministic post-processing as the gated arm.
            logs, _ = remap_ids(i, logs)
            target = parse_ts(gt["root_cause_timestamp"]) if gt.get("root_cause_timestamp") else None
            if target:
                logs, _ = shift_timestamps(logs, target)
            (LOG_DIR / f"{i}.txt").write_text(logs + "\n")
            rec = {"id": i, "status": "accepted" if ok else "needs_review", "attempts": attempts,
                   "E_withheld": round(leakage_ratio(gt["root_cause"], logs), 4),
                   "E_gated": round(leakage_ratio(gt["root_cause"], inc["gated_logs"]), 4),
                   "n_symptom_sentences": ctx["n_symptom_sentences"], "context": ctx,
                   "reasons": reasons}
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"{i}: {rec['status']} after {attempts}, E withheld={rec['E_withheld']} "
                  f"gated={rec['E_gated']}, symptom sentences={ctx['n_symptom_sentences']}", flush=True)


def phase_pipeline():
    sys.path.insert(0, str(RESEARCH / "experiments" / "accuracy"))
    import run_experiment as accuracy  # the LogChain runner (parse -> chain -> narrative)
    gen = read_jsonl(OUT / "generation.jsonl")
    out = OUT / "narratives.jsonl"
    done = read_jsonl(out)
    print(f"pipeline host {accuracy.CONFIG['ollama_host']}; {len(gen)} generated incidents")
    with open(out, "a") as fh:
        for i in sorted(gen):
            if i in done:
                continue
            runs = {"gated": accuracy.run_logchain(incident(i)["gated_logs"]),
                    "withheld": accuracy.run_logchain((LOG_DIR / f"{i}.txt").read_text())}
            if any(accuracy.pipeline_failed(r) for r in runs.values()):
                # An outage is not an answer: nothing is written, and the next run tries again.
                print(f"{i}: model endpoint failed, not recorded; rerun to retry", flush=True)
                continue
            rec = {"id": i}
            for arm, r in runs.items():
                rec[arm] = r["narrative"]
                rec[f"{arm}_parse"] = r.get("parse_stats", {})
                rec[f"{arm}_parse_errors"] = r.get("parse_error_text", [])
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"{i}: gated={rec['gated'][:70]!r} | withheld={rec['withheld'][:70]!r}", flush=True)
    missing = sorted(set(gen) - set(read_jsonl(out)))
    if missing:
        sys.exit(f"{len(missing)} incidents not recorded ({missing[:5]} ...): run the pipeline phase again")


def phase_judge(judge_name: str):
    sys.path.insert(0, str(RESEARCH / "experiments" / "positive_control"))
    from run_multi_judge import make_judge  # accuracy's prompt and parsing, same hosts
    narr = read_jsonl(OUT / "narratives.jsonl")
    out = OUT / f"judged_{judge_name}.jsonl"
    done = read_jsonl(out)
    judge = make_judge(judge_name)
    order = sorted(narr)
    random.Random(SEED).shuffle(order)
    with open(out, "a") as fh:
        for i in order:
            if i in done and all(done[i].get(arm) is not None for arm in ("gated", "withheld")):
                continue                      # unscored (outage) records are retried
            truth = incident(i)["gt"]["root_cause"]
            arms = ["gated", "withheld"]
            random.Random(f"{SEED}-{i}").shuffle(arms)
            rec = {"id": i, "first": arms[0]}
            for arm in arms:
                rec[arm] = judge.score(narr[i][arm], truth)
            rec["judge_model"] = judge.last_model      # the model name the response returned
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"{judge_name} {i}: gated={rec['gated']} withheld={rec['withheld']}", flush=True)


def phase_agg():
    from scipy.stats import wilcoxon
    gen = read_jsonl(OUT / "generation.jsonl")
    report = {"generated": datetime.now().isoformat(), "n_sampled": N_SAMPLE, "seed": SEED,
              "generator": GEN["model"],
              "gate_pass": sum(r["status"] == "accepted" for r in gen.values()),
              "E": {arm: round(statistics.mean(r[f"E_{arm}"] for r in gen.values()), 4)
                    for arm in ("gated", "withheld")},
              "with_symptom_sentences": sum(r["n_symptom_sentences"] > 0 for r in gen.values()),
              "by_judge": {}}
    for f in sorted(OUT.glob("judged_*.jsonl")):
        rows = [r for r in read_jsonl(f).values() if r.get("gated") is not None and r.get("withheld") is not None]
        if not rows:
            continue
        g = [r["gated"] for r in rows]
        w = [r["withheld"] for r in rows]
        d = [round(a - b, 6) for a, b in zip(g, w)]      # rounded, so that equal differences tie in the test
        nz = [x for x in d if x]
        entry = {"n": len(rows), "gated_mean": round(statistics.mean(g), 4),
                 "withheld_mean": round(statistics.mean(w), 4),
                 "mean_delta_gated_minus_withheld": round(statistics.mean(d), 4),
                 "wilcoxon_p": float(f"{wilcoxon(nz).pvalue:.3g}") if len(nz) > 1 else None}
        for label, keep in (("header_only", lambda r: gen[r["id"]]["n_symptom_sentences"] == 0),
                            ("with_symptoms", lambda r: gen[r["id"]]["n_symptom_sentences"] > 0)):
            sub = [r for r in rows if keep(r)]
            if sub:
                entry[label] = {"n": len(sub),
                                "mean_delta": round(statistics.mean(r["gated"] - r["withheld"] for r in sub), 4)}
        report["by_judge"][f.stem.replace("judged_", "")] = entry
    (OUT / "withheld_cause.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", required=True, choices=["gen", "pipeline", "judge", "agg"])
    ap.add_argument("--judge", choices=["claude", "qwen", "llama"])
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.phase == "gen":
        phase_gen()
    elif args.phase == "pipeline":
        phase_pipeline()
    elif args.phase == "judge":
        if not args.judge:
            raise SystemExit("--judge required")
        phase_judge(args.judge)
    else:
        phase_agg()


if __name__ == "__main__":
    main()
