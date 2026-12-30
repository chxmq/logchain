#!/usr/bin/env python3
"""
Positive control under every judge family, all arms in one session.

Per incident, in a seeded random order, one judge scores the pipeline
narrative on the leaky, the gated and the same-generator logs, the random line
of each, and the other readers of experiments 2 and 3 on the leaky and gated
logs.  Any drift within a session therefore hits every arm equally, and the
positive control and the same-generator control share their gated scores.
The session itself is the positive_control table of tools/judge_tables.py;
this file holds the judges every table uses (make_judge).

Judges (prompt and score parsing are accuracy's JudgeClient, unchanged):
  claude claude-haiku-5-5, Anthropic API; CLAUDE_MODEL overrides  (ANTHROPIC_API_KEY)
  qwen   qwen3:32b via Ollama                                 (QWEN_HOST)
  llama  llama3.3:70b via Ollama, open weights                (LLAMA_HOST)

Rows go to results/positive_control/multi_judge/judged_<judge>.jsonl
(RESULTS_DIR moves the results folder); resumable.  Aggregate with
analyze_inflation.py.

Usage:  python run_multi_judge.py --judge claude|qwen|llama [--shard K/N] [--items a,b]
        (--shard: judge only every N-th incident of the seeded order, so N
        copies can share one server)
"""

import os
import sys
from pathlib import Path

RESEARCH = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RESEARCH / "experiments" / "accuracy"))
import run_experiment as accuracy  # noqa: E402  (JudgeClient: identical prompt + parsing)


def make_judge(name: str):
    """accuracy's judge under the name the result files use."""
    key = name
    config = accuracy.CONFIG["judges"][key]
    host_var = config.get("host_env")
    if host_var and not (os.environ.get(host_var) or os.environ.get("OLLAMA_HOST")):
        raise SystemExit(f"set {host_var} (or OLLAMA_HOST) to the Ollama endpoint serving {config['model']}")
    judge = accuracy.JudgeClient(key)
    judge.judge_name = name
    return judge


def main():
    sys.path.insert(0, str(RESEARCH / "tools"))
    import judge_tables
    judge_tables.main(["--table", "positive_control", *sys.argv[1:]])


if __name__ == "__main__":
    main()
