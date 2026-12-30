#!/usr/bin/env python3
"""
The two prompts that wrote the 200 leaky logs, and the command that wrote the last four.

Both prompts hand the model the documented root cause and do not ask it to hide it.
  whole_summary_prompt  186 logs, written before the leakage was found: the metadata and the
                        whole postmortem summary, "leading to the root cause"
  leaky_prompt          14 logs: the category and the first 500 characters of the postmortem.
                        Ten were written before the leakage was found (incident_001 051 096 102
                        117 118 145 150 152 157); four (incident_236 to 239) were written later
                        by this script, so that every synthetic incident has a pair
The model is llama3.2:3b at temperature 0.7, without a seed.  repeat_generation rebuilds the
prompt of a stored log from the commit that added it.

This script writes logs_leaky.txt ONLY, for the positive control.  It never touches
logs.txt, which check_log_leakage.py gates.

Usage:
  OLLAMA_HOST=... uv run --with ollama python research/tools/generate_leaky.py --only incident_236
  OLLAMA_HOST=... uv run --with ollama python research/tools/generate_leaky.py --missing
"""

import argparse
import json
import os
from pathlib import Path

import ollama

INCIDENT_DIR = Path(__file__).resolve().parents[1] / "data" / "real_incidents"
MODEL = "llama3.2:3b"          # the generator of the leaky logs
POSTMORTEM_CONTEXT_LIMIT = 2000
PROMPT_CONTEXT_LIMIT = 500


def whole_summary_prompt(meta: dict, gt: dict, postmortem: str) -> str:
    return f"""Generate a semi-realistic log snippet (15-20 lines) for the following IT incident.
The logs should include timestamps, service names, log levels (INFO, WARNING, ERROR, CRITICAL), and messages that reflect the progression of the incident leading to the root cause.

Metadata: {json.dumps(meta)}
Root Cause: {gt['root_cause']}
Post-mortem Summary:
{postmortem}

Format the output as a plain text log file. Do not include any explanation or markdown formatting. Just the log lines.
Example output:
2024-01-01 10:00:00 [INFO] service-a: Starting request handling
2024-01-01 10:00:05 [ERROR] service-b: Database connection timeout
"""


def leaky_prompt(gt: dict, postmortem: str) -> str:
    # Answer-conditioned on purpose: the prompt names the root cause.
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
                    help="all synthetic incidents lacking logs_leaky.txt")
    args = ap.parse_args()

    client = ollama.Client(host=os.environ.get("OLLAMA_HOST", "http://localhost:11435"),
                           timeout=300)
    dirs = sorted(INCIDENT_DIR.glob("incident_*"))
    if args.only:
        dirs = [INCIDENT_DIR / args.only]
    done = 0
    for d in dirs:
        gt_path, pm_path = d / "ground_truth.json", d / "postmortem.md"
        out = d / "logs_leaky.txt"
        if not gt_path.exists():
            continue
        gt = json.loads(gt_path.read_text())
        if gt.get("logs_available"):
            continue  # real telemetry: never generate anything for these
        if args.missing and out.exists():
            continue
        postmortem = pm_path.read_text()[:POSTMORTEM_CONTEXT_LIMIT] if pm_path.exists() else ""
        resp = client.generate(model=MODEL, prompt=leaky_prompt(gt, postmortem),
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
