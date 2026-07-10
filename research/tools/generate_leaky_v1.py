#!/usr/bin/env python3
"""
Deliberately generate ANSWER-LEAKING (v1-style) logs for new synthetic
incidents — positive-control treatment arm ONLY.

The original v1 logs (the leakage accident this project quantifies) were
produced by manage.py's deprecated generator, whose prompt handed the model
the ground-truth root cause. Incidents added after the repair never had v1
logs, so the positive control (exp11) cannot include them unless the leaky
condition is generated deliberately, as a controlled treatment. This script
reproduces the original prompt shape and model (llama3.2:3b, temperature
0.7) and writes to logs_leaky_v1.txt ONLY. It never touches logs.txt, and
check_log_leakage.py continues to gate logs.txt as usual.

Usage:
  OLLAMA_HOST=... uv run --with ollama python research/tools/generate_leaky_v1.py --only incident_236
  OLLAMA_HOST=... uv run --with ollama python research/tools/generate_leaky_v1.py --missing
"""

import argparse
import json
import os
from pathlib import Path

import ollama

INCIDENT_DIR = Path(__file__).resolve().parents[1] / "data" / "real_incidents"
MODEL = "llama3.2:3b"          # same family/size as the original v1 generator
POSTMORTEM_CONTEXT_LIMIT = 2000
PROMPT_CONTEXT_LIMIT = 500


def v1_prompt(gt: dict, postmortem: str) -> str:
    # Faithful reproduction of the deprecated manage.py generate_logs prompt.
    return f"""Generate realistic log entries (15-20 lines) for this incident.
Include timestamps, service names, log levels, and messages showing incident progression.

Category: {gt.get('category', 'Unknown')}
Root Cause: {gt.get('root_cause', 'Unknown')}
Context: {postmortem[:PROMPT_CONTEXT_LIMIT]}

Output ONLY log lines, no markdown or explanations:"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="single incident, e.g. incident_236")
    ap.add_argument("--missing", action="store_true",
                    help="all synthetic incidents lacking logs_leaky_v1.txt")
    args = ap.parse_args()

    client = ollama.Client(host=os.environ.get("OLLAMA_HOST", "http://localhost:11435"),
                           timeout=300)
    dirs = sorted(INCIDENT_DIR.glob("incident_*"))
    if args.only:
        dirs = [INCIDENT_DIR / args.only]
    done = 0
    for d in dirs:
        gt_path, pm_path = d / "ground_truth.json", d / "postmortem.md"
        out = d / "logs_leaky_v1.txt"
        if not gt_path.exists():
            continue
        gt = json.loads(gt_path.read_text())
        if gt.get("logs_available"):
            continue  # real telemetry: never generate anything for these
        if args.missing and out.exists():
            continue
        postmortem = pm_path.read_text()[:POSTMORTEM_CONTEXT_LIMIT] if pm_path.exists() else ""
        resp = client.generate(model=MODEL, prompt=v1_prompt(gt, postmortem),
                               options={"temperature": 0.7})
        text = resp["response"].strip()
        if text.startswith("```"):
            text = "\n".join(text.split("\n")[1:-1])
        out.write_text(text.rstrip() + "\n")
        done += 1
        print(f"{d.name}: wrote {len(text.splitlines())} leaky lines -> {out.name}")
    print(f"done: {done} incidents")


if __name__ == "__main__":
    main()
