#!/usr/bin/env python3
"""
Experiment 12: Second-order (same-family) leakage test.

The v2 benchmark deliberately generates logs with a DIFFERENT model family
(qwen2.5-coder:32b) than the pipeline under test (Llama 3.2 3B). This
experiment measures whether that precaution matters: it regenerates a
sample of incidents' logs with Llama 3.2 3B itself --- same symptom-only
prompt, same leakage validation gate --- and compares pipeline scores on
same-family vs cross-family logs for identical incidents.

A significant score increase on same-family logs (despite both passing the
lexical gate) would demonstrate second-order STYLISTIC leakage that no
lexical audit catches, making cross-family generation a mandatory rule for
synthetic benchmarks. A null result validates the v2 protocol.

Outputs: data/cross_family.json (paired scores + Wilcoxon).
Requires OLLAMA_HOST, OPENAI_API_KEY.
"""

import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "app" / "backend"))
sys.path.insert(0, str(ROOT / "research" / "tools"))

from app.log_parser import LogParser
from app.graph_generator import GraphGenerator
from app.context_builder import ContextBuilder
from app.prompts import summary_prompt
from regenerate_symptom_logs import build_prompt, strip_fences, CONFIG as REGEN_CONFIG
from check_log_leakage import validate_candidate, leakage_ratio

import ollama
from openai import OpenAI

INCIDENT_DIR = ROOT / "research" / "data" / "real_incidents"
EXP07 = ROOT / "research" / "results" / "multi_judge_validation" / "results_gpt.json"
OUT_DIR = Path(__file__).parent / "data"
GEN_MODEL = "llama3.2:3b"      # SAME family as the pipeline parser
N_INCIDENTS = 50
ATTEMPTS = 6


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


def pipeline_narrative(logs, client):
    chain = LogParser(model="llama3.2:3b", timeout=180).parse_log(logs)
    dag = GraphGenerator(chain).generate_dag()
    ctx = ContextBuilder(dag).build_context()
    r = client.generate(model="llama3.2:3b",
                        prompt=summary_prompt("\n".join(ctx.causal_chain)),
                        format="json",
                        options={"temperature": 0.2, "num_ctx": 8192})
    return json.loads(r.response).get("root_cause", "") or ""


def judge(oc, pred, gt):
    if not pred or len(pred.strip()) < 5:
        return 0.0
    prompt = (f"Compare these two root cause descriptions and rate their similarity "
              f"from 0.0 to 1.0.\n\nGround Truth: {gt}\nPrediction: {pred}\n\n"
              f"Respond with ONLY a number between 0.0 and 1.0:")
    for _ in range(3):
        try:
            r = oc.chat.completions.create(model="gpt-4o-mini",
                                           messages=[{"role": "user", "content": prompt}],
                                           temperature=0.0, max_tokens=10)
            return max(0.0, min(1.0, float(r.choices[0].message.content.strip())))
        except Exception:
            time.sleep(2)
    return None


def main():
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

    cross_scores = {i["id"]: i["avg_score"]
                    for i in json.loads(EXP07.read_text())["incidents"]
                    if i.get("avg_score") is not None}

    client = ollama.Client(host=os.environ.get("OLLAMA_HOST", "http://localhost:11435"),
                           timeout=300)
    oc = OpenAI()

    cases = [d for d in sorted(INCIDENT_DIR.glob("incident_*"))
             if d.name in cross_scores
             and not json.loads((d / "ground_truth.json").read_text()).get("logs_available")]
    cases = cases[:5 if os.environ.get("SMOKE_TEST") else N_INCIDENTS]
    print(f"Cross-family test over {len(cases)} incidents (generator: {GEN_MODEL})")

    results = []
    for i, d in enumerate(cases, 1):
        if d.name in done:
            results.append(done[d.name])
            continue
        gt = json.loads((d / "ground_truth.json").read_text())
        pm = (d / "postmortem.md").read_text() if (d / "postmortem.md").exists() else ""
        try:
            logs, ratio, gate_ok = generate_same_family_logs(client, gt, pm)
            pred = pipeline_narrative(logs, client)
            s = judge(oc, pred, gt["root_cause"])
        except Exception as e:
            print(f"[{i}/{len(cases)}] {d.name}: FAILED {type(e).__name__}: {e}")
            continue
        rec = {"id": d.name, "same_family_score": s, "cross_family_score": cross_scores[d.name],
               "leakage_ratio": round(ratio, 3), "gate_passed": gate_ok}
        results.append(rec)
        with open(checkpoint, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"[{i}/{len(cases)}] {d.name}: same-family={s} cross-family={cross_scores[d.name]} "
              f"(leakage {ratio:.2f}, gate {'ok' if gate_ok else 'FAIL'})")

    paired = [(r["same_family_score"], r["cross_family_score"])
              for r in results if r.get("same_family_score") is not None]
    same = [a for a, _ in paired]
    cross = [b for _, b in paired]
    from scipy.stats import wilcoxon
    deltas = [a - b for a, b in paired]
    stat, p = (wilcoxon(same, cross) if any(d != 0 for d in deltas) else (None, 1.0))
    report = {
        "n": len(paired),
        "same_family_mean": round(statistics.mean(same), 4),
        "cross_family_mean": round(statistics.mean(cross), 4),
        "mean_delta": round(statistics.mean(deltas), 4),
        "wilcoxon_p": float(p),
        "generator_same": GEN_MODEL, "generator_cross": "qwen2.5-coder:32b",
        "all_gates_passed": all(r.get("gate_passed") for r in results),
    }
    (OUT_DIR / "cross_family.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
