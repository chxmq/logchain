#!/usr/bin/env python3
"""
Positive control under every judge family, both arms in one session.

The published inflation ratio was scored by GPT-4o-mini alone, and its leaky
and gated arms were judged in different sessions.  This re-judges the SAME
197 paired narratives (leaky: regenerated with the identical pipeline and
stored in full; gated: the frozen experiment-07 narratives) with each judge
family, interleaving the two arms incident by incident in a seeded random
order so any session drift hits both arms equally.

Judges (prompt and score parsing are experiment 07's JudgeClient, unchanged):
  gpt    gpt-4o-mini, OpenAI API                     (OPENAI_API_KEY)
  qwen   qwen3:32b via Ollama                        (QWEN_HOST)
  llama  llama3.3:70b via Ollama, same open weights as the Groq-hosted
         llama-3.3-70b-versatile used in the main evaluation, which Groq has retired
                                                     (LLAMA_HOST)

Checkpointed per (judge, incident) to
results/positive_control/multi_judge/judged_<judge>.jsonl; resumable.
Aggregate with analyze_inflation.py.

Usage:  python run_multi_judge.py --judge gpt|qwen|llama [--shard K/N]
        (--shard: judge only every N-th incident of the seeded order, so N
        copies can share one server)
"""

import argparse
import json
import os
import random
import sys
from pathlib import Path

import ollama

RESEARCH = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RESEARCH / "experiments" / "multi_judge_validation"))
import run_experiment as exp07  # noqa: E402  (JudgeClient: identical prompt + parsing)

NARRATIVES = RESEARCH / "results" / "positive_control" / "single_session"
OUT_DIR = RESEARCH / "results" / "positive_control" / "multi_judge"
INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
SEED = 42
OLLAMA_JUDGES = {"qwen": ("qwen3:32b", "QWEN_HOST"), "llama": ("llama3.3:70b", "LLAMA_HOST")}


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def make_judge(name: str):
    if name == "gpt":
        return exp07.JudgeClient("gpt")
    model, host_var = OLLAMA_JUDGES[name]
    host = os.environ.get(host_var) or os.environ.get("OLLAMA_HOST")
    if not host:
        raise SystemExit(f"set {host_var} (or OLLAMA_HOST) to the Ollama endpoint serving {model}")
    judge = exp07.JudgeClient("qwen")          # an ollama-type client
    judge.judge_name = name
    judge.judge_config = {"model": model, "type": "ollama"}
    judge.client = ollama.Client(host=host, timeout=900)
    return judge


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", required=True, choices=["gpt", *OLLAMA_JUDGES])
    ap.add_argument("--shard", default="0/1")
    args = ap.parse_args()

    leaky = {k: v["v1_narrative"] for k, v in read_jsonl(NARRATIVES / "v1_narratives_regen.jsonl").items()}
    gated = {k: v["v2_narrative"] for k, v in read_jsonl(NARRATIVES / "v2_narratives_frozen.jsonl").items()}
    ids = sorted(set(leaky) & set(gated))
    truth = {i: json.loads((INCIDENT_DIR / i / "ground_truth.json").read_text())["root_cause"] for i in ids}

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"judged_{args.judge}.jsonl"
    done = read_jsonl(out)
    judge = make_judge(args.judge)

    rng = random.Random(SEED)
    order = ids[:]
    rng.shuffle(order)
    k, n_shards = map(int, args.shard.split("/"))
    order = [i for pos, i in enumerate(order) if pos % n_shards == k]
    print(f"{args.judge} shard {args.shard}: {len(ids)} paired incidents, {len(done)} already judged")
    with open(out, "a") as fh:
        for n, i in enumerate(order, 1):
            if i in done and done[i].get("leaky") is not None and done[i].get("gated") is not None:
                continue
            arms = ["leaky", "gated"]
            rng_i = random.Random(f"{SEED}-{i}")
            rng_i.shuffle(arms)
            rec = {"id": i, "first": arms[0]}
            for arm in arms:
                rec[arm] = judge.score((leaky if arm == "leaky" else gated)[i], truth[i])
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"[{n}/{len(order)}] {i}: leaky={rec['leaky']} gated={rec['gated']}", flush=True)


if __name__ == "__main__":
    main()
