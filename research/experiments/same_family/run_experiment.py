#!/usr/bin/env python3
"""
Same-family control: a test for second-order (stylistic) leakage.

The gated benchmark deliberately generates logs with a DIFFERENT model family
(qwen2.5-coder:32b) than the pipeline under test (Llama 3.2 3B). This
experiment measures whether that precaution matters: it regenerates the logs
of the first 50 synthetic incidents with Llama 3.2 3B itself --- same
symptom-only prompt, same leakage validation gate --- and compares pipeline
scores on same-family vs cross-family logs for identical incidents.

A significant score increase on same-family logs (despite both passing the
lexical gate) would demonstrate second-order STYLISTIC leakage that no
lexical audit catches, making cross-family generation a mandatory rule for
synthetic benchmarks. A null result validates the gated protocol.

Steps (each resumable; outputs in data/, or in $RESULTS_DIR/same_family/):
  gen     same-family logs and the pipeline narrative on them     OLLAMA_HOST (llama3.2:3b)
          -> logs/<id>.txt, narratives.jsonl
  judging both arms of an incident in one session: the narrative on the
          same-family logs and the narrative on the gated logs
          (accuracy/predictions.jsonl, tools/write_narratives.py --set gated)
          tools/judge_tables.py --table same_family --judge claude
  agg     paired scores and Wilcoxon -> checkpoint.jsonl, cross_family.json

A run is stored only when every model call answered: a failed generation, a
pipeline the endpoint broke or a parser call that timed out is run again by the
next invocation.

Usage:
  OLLAMA_HOST=http://localhost:11434 python run_experiment.py --phase gen
  python run_experiment.py --phase agg
SMOKE_TEST=N takes the first N incidents.
"""

import argparse
import json
import os
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tools"))
sys.path.insert(0, str(ROOT / "research" / "experiments" / "accuracy"))

import run_experiment as accuracy  # the cross-family arm's runner: same parse, chain, prompt, temperature 0, seed 42
from regenerate_symptom_logs import build_prompt, strip_fences, CONFIG as REGEN_CONFIG
from check_log_leakage import validate_candidate, leakage_ratio
from write_narratives import runtime

import ollama

INCIDENT_DIR = ROOT / "research" / "data" / "real_incidents"
OUT_DIR = (Path(os.environ["RESULTS_DIR"]) / "same_family" if os.environ.get("RESULTS_DIR")
           else Path(__file__).parent / "data")
GEN_MODEL = "llama3.2:3b"      # SAME family as the pipeline parser
N_INCIDENTS = 50
ATTEMPTS = 6


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def cases() -> list:
    """The first 50 synthetic incidents."""
    found = [d for d in sorted(INCIDENT_DIR.glob("incident_*"))
             if not json.loads((d / "ground_truth.json").read_text()).get("logs_available")]
    return found[:int(os.environ["SMOKE_TEST"]) if os.environ.get("SMOKE_TEST") else N_INCIDENTS]


def generate_same_family_logs(client, gt, postmortem):
    best = None
    for attempt in range(ATTEMPTS):
        resp = client.generate(model=GEN_MODEL,
                               prompt=build_prompt(gt, postmortem, attempt),
                               options={"temperature": REGEN_CONFIG["temperature"]})
        cand = strip_fences(resp["response"])
        ok, _ = validate_candidate(gt.get("root_cause", ""), cand,
                                   max_ratio=REGEN_CONFIG["max_leakage_ratio"],
                                   min_lines=REGEN_CONFIG["min_lines"],
                                   require_correlation=True)
        ratio = leakage_ratio(gt.get("root_cause", ""), cand)
        if best is None or ratio < best[0]:
            best = (ratio, cand, ok)
        if ok:
            return cand, ratio, True
    return best[1], best[0], best[2]


def phase_gen():
    (OUT_DIR / "logs").mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "narratives.jsonl"
    done = read_jsonl(out)
    client = ollama.Client(host=os.environ.get("OLLAMA_HOST", "http://localhost:11435"), timeout=300)
    todo = [d for d in cases() if d.name not in done]
    start = runtime((GEN_MODEL,))
    print(f"Same-family logs for {len(todo)} incidents ({len(done)} stored); generator {GEN_MODEL}; runtime {start}", flush=True)
    with open(out, "a") as fh:
        for n, d in enumerate(todo, 1):
            gt = json.loads((d / "ground_truth.json").read_text())
            pm = (d / "postmortem.md").read_text() if (d / "postmortem.md").exists() else ""
            try:
                logs, ratio, gate_ok = generate_same_family_logs(client, gt, pm)
            except Exception as e:
                print(f"[{n}/{len(todo)}] {d.name}: generation FAILED, not stored: {type(e).__name__}: {e}", flush=True)
                continue
            preds = accuracy.run_logchain(logs)
            broken = [preds["line"]] if accuracy.pipeline_failed(preds) else accuracy.parse_call_failures(preds)
            if broken:
                print(f"[{n}/{len(todo)}] {d.name}: a model call failed, not stored: {broken[0][:120]}", flush=True)
                continue
            if runtime((GEN_MODEL,)) != start:
                raise SystemExit(f"the runtime changed during {d.name}; nothing written for it")
            (OUT_DIR / "logs" / f"{d.name}.txt").write_text(logs + "\n")
            fh.write(json.dumps({"id": d.name, "narrative": preds["narrative"], "line": preds["line"],
                                 "leakage_ratio": round(ratio, 3), "gate_passed": gate_ok,
                                 "parse_stats": preds.get("parse_stats", {}),
                                 "parse_error_text": preds.get("parse_error_text", []), "runtime": start}) + "\n")
            fh.flush()
            print(f"[{n}/{len(todo)}] {d.name}: leakage {ratio:.2f}, gate {'ok' if gate_ok else 'FAIL'}: "
                  f"{preds['narrative'][:70]!r}", flush=True)
    missing = [d.name for d in cases() if d.name not in read_jsonl(out)]
    if missing:
        sys.exit(f"{len(missing)} incidents not stored ({missing[:5]} ...): run the gen phase again")


def phase_agg():
    from scipy.stats import wilcoxon
    narr = read_jsonl(OUT_DIR / "narratives.jsonl")
    judged = read_jsonl(OUT_DIR / "judged_claude.jsonl")
    results = [{"id": i, "same_family_score": judged[i]["same_family"], "cross_family_score": judged[i]["cross_family"],
                "leakage_ratio": narr[i]["leakage_ratio"], "gate_passed": narr[i]["gate_passed"]}
               for i in sorted(narr) if judged.get(i, {}).get("same_family") is not None
               and judged[i].get("cross_family") is not None]
    if not results:
        raise SystemExit(f"no judged pair in {OUT_DIR}: run tools/judge_tables.py --table same_family --judge claude")
    (OUT_DIR / "checkpoint.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results))

    same = [r["same_family_score"] for r in results]
    cross = [r["cross_family_score"] for r in results]
    deltas = [round(a - b, 6) for a, b in zip(same, cross)]      # rounded, so that equal differences tie in the test
    p = wilcoxon(deltas).pvalue if any(deltas) else 1.0
    report = {
        "n": len(results),
        "pipeline_failures_excluded": len(cases()) - len(results),
        "same_family_mean": round(statistics.mean(same), 4),
        "cross_family_mean": round(statistics.mean(cross), 4),
        "mean_delta": round(statistics.mean(deltas), 4),
        "wilcoxon_p": float(p),
        "generator_same": GEN_MODEL, "generator_cross": "qwen2.5-coder:32b",
        "all_gates_passed": all(r.get("gate_passed") for r in results),
    }
    kept = [r for r in results if r.get("gate_passed")]      # the logs that passed the leakage gate
    kd = [round(r["same_family_score"] - r["cross_family_score"], 6) for r in kept]
    report["gate_passing"] = {"n": len(kept),
                              "mean_delta": round(statistics.mean(kd), 4) if kd else None,
                              "wilcoxon_p": float(wilcoxon(kd).pvalue) if any(kd) else 1.0}
    (OUT_DIR / "cross_family.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", required=True, choices=["gen", "agg"])
    args = ap.parse_args()
    {"gen": phase_gen, "agg": phase_agg}[args.phase]()


if __name__ == "__main__":
    main()
