#!/usr/bin/env python3
"""
Experiment 11: Full-scale positive control for the leakage finding.

Runs the identical pipeline (parse -> chain -> narrative) on the PRESERVED
v1 answer-leaking logs for every incident that has them, judges the result
(GPT-4o-mini, temperature 0), and pairs each score with the same incident's
v2 (symptom-only) score from experiment 07. Reports the per-incident score
inflation and a bootstrap 95% CI on the v1/v2 mean ratio --- replacing the
n=8 spot check with the full n~196 comparison a reviewer rightly demanded.

Checkpointed and resumable. Requires OLLAMA_HOST (pipeline) and
OPENAI_API_KEY (judge).
"""

import json
import os
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app" / "backend"))
from app.log_parser import LogParser
from app.graph_generator import GraphGenerator
from app.context_builder import ContextBuilder
from app.prompts import summary_prompt

import ollama
from openai import OpenAI

INCIDENT_DIR = Path(__file__).resolve().parents[2] / "data" / "real_incidents"
EXP07 = Path(__file__).resolve().parents[1] / "multi_judge_validation" / "data" / "results_gpt.json"
OUT_DIR = Path(__file__).parent / "data"
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11435")
SEED = 42
BOOT_N = 10_000


def narrative_for(logs: str, client: ollama.Client) -> str:
    chain = LogParser(model="llama3.2:3b", timeout=180).parse_log(logs)
    dag = GraphGenerator(chain).generate_dag()
    ctx = ContextBuilder(dag).build_context()
    resp = client.generate(model="llama3.2:3b",
                           prompt=summary_prompt("\n".join(ctx.causal_chain)),
                           format="json",
                           options={"temperature": 0.2, "num_ctx": 8192})
    return json.loads(resp.response).get("root_cause", "") or ""


def judge(oc: OpenAI, pred: str, gt: str):
    if not pred or len(pred.strip()) < 5:
        return 0.0
    prompt = (f"Compare these two root cause descriptions and rate their similarity "
              f"from 0.0 to 1.0.\n\nGround Truth: {gt}\nPrediction: {pred}\n\n"
              f"Respond with ONLY a number between 0.0 and 1.0:")
    for attempt in range(3):
        try:
            r = oc.chat.completions.create(model="gpt-4o-mini",
                                           messages=[{"role": "user", "content": prompt}],
                                           temperature=0.0, max_tokens=10)
            return max(0.0, min(1.0, float(r.choices[0].message.content.strip())))
        except Exception as e:
            print(f"  judge attempt {attempt+1} failed: {e}")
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

    v2_scores = {i["id"]: i["avg_score"]
                 for i in json.loads(EXP07.read_text())["incidents"]
                 if i.get("avg_score") is not None}

    client = ollama.Client(host=OLLAMA_HOST, timeout=180)
    oc = OpenAI()

    cases = sorted(d for d in INCIDENT_DIR.glob("incident_*")
                   if (d / "logs_leaky_v1.txt").exists() and d.name in v2_scores)
    if os.environ.get("SMOKE_TEST"):
        cases = cases[:5]
    print(f"Positive control over {len(cases)} incidents with v1 logs + v2 scores")

    results = []
    for i, d in enumerate(cases, 1):
        if d.name in done:
            results.append(done[d.name])
            continue
        gt = json.loads((d / "ground_truth.json").read_text())["root_cause"]
        try:
            pred = narrative_for((d / "logs_leaky_v1.txt").read_text(), client)
            s = judge(oc, pred, gt)
        except Exception as e:
            print(f"[{i}/{len(cases)}] {d.name}: FAILED {type(e).__name__}: {e}")
            continue
        rec = {"id": d.name, "v1_score": s, "v2_score": v2_scores[d.name],
               "v1_pred": pred[:160]}
        results.append(rec)
        with open(checkpoint, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        print(f"[{i}/{len(cases)}] {d.name}: v1={s} v2={v2_scores[d.name]}")

    paired = [(r["v1_score"], r["v2_score"]) for r in results if r["v1_score"] is not None]
    v1m = statistics.mean(a for a, _ in paired)
    v2m = statistics.mean(b for _, b in paired)
    rng = random.Random(SEED)
    ratios = sorted(
        (lambda s: statistics.mean(a for a, _ in s) / max(statistics.mean(b for _, b in s), 1e-9))
        ([rng.choice(paired) for _ in paired]) for _ in range(BOOT_N)
    )
    report = {
        "n": len(paired),
        "v1_mean": round(v1m, 4), "v2_mean": round(v2m, 4),
        "inflation_ratio": round(v1m / v2m, 3),
        "inflation_ratio_ci95": [round(ratios[int(0.025 * BOOT_N)], 3),
                                 round(ratios[int(0.975 * BOOT_N)], 3)],
        "judge": "gpt-4o-mini", "seed": SEED,
    }
    (OUT_DIR / "positive_control.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
