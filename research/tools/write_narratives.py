#!/usr/bin/env python3
"""
Run the LogChain pipeline over a set of logs and store every output in full.

The pipeline is accuracy's run_logchain (parse, chain, narrative; llama3.2:3b,
temperature 0, seed 42), unchanged.  Each row holds the whole narrative, the
heuristic line, the parse statistics, the text of every parse error, and the
Ollama version and model digest that produced it.

Sets (--set), written under RESULTS_DIR, the results folder of the run, which
must be set (research/results is the committed one):
  gated           250 incidents, logs.txt (gated or real)     accuracy/predictions.jsonl
  leaky           200 synthetic incidents, logs_leaky.txt     positive_control/predictions.jsonl
  same_generator  200 synthetic incidents, the logs of        same_generator/predictions.jsonl
                  same_generator --phase gen
  repeat          the 200 synthetic logs.txt a second time,   accuracy/predictions_repeat.jsonl
                  identical settings (run-to-run difference)
  masked_words    200 synthetic incidents, the leaky logs with      cause_masking/predictions_masked_words.jsonl
                  every content word of the cause replaced
                  (cause_masking/logs_masked_words.jsonl)
  masked_lines    200 synthetic incidents, the leaky logs without   cause_masking/predictions_masked_lines.jsonl
                  every line that holds such a word
                  (cause_masking/logs_masked_lines.jsonl)
  rag             250 incidents: the gated narrative          baselines/rag.jsonl
                  re-articulated with its leave-one-out
                  neighbour (retrieval and prompt of
                  baselines; needs the gated set)

A run is not an answer when a model call failed: the endpoint broke the run, or
a parser call timed out and the parser's deterministic handlers answered in its
place.  Such a run goes to failures.jsonl beside the output, with the error
text, and the incident is run again by the next invocation.  PARSE_TIMEOUT
(seconds, default 180) lets a slow parser call finish; it cannot change an
answer.  The job stops if the Ollama version or a model digest changes while a
file is being written: one file, one runtime.

Usage:
  OLLAMA_HOST=http://localhost:11434 python write_narratives.py --set gated
  python write_narratives.py --self-check
Resumable: an incident already in the output is skipped.  SMOKE_TEST=N takes
the first N incidents of the set.  Exit 1 while any incident is missing.
"""

import argparse
import importlib.util
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

RESEARCH = Path(__file__).resolve().parents[1]
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11435")
MAX_CONSECUTIVE_FAILURES = 5

def masked_logs(kind: str):
    """The logs of cause_masking for one masking, by incident id (KeyError or OSError when absent)."""
    rows = {}

    def get(i: str) -> str:
        if not rows:
            rows.update(read_jsonl(RESULTS / "cause_masking" / f"logs_masked_{kind}.jsonl"))
        return rows[i]["logs"]

    return get


# set: (output file, synthetic incidents only, the log text of an incident)
SETS = {
    "gated": ("accuracy/predictions.jsonl", False, lambda i: (INCIDENT_DIR / i / "logs.txt").read_text()),
    "leaky": ("positive_control/predictions.jsonl", True, lambda i: (INCIDENT_DIR / i / "logs_leaky.txt").read_text()),
    "same_generator": ("same_generator/predictions.jsonl", True,
                       lambda i: (RESULTS / "same_generator" / "logs" / f"{i}.txt").read_text()),
    "repeat": ("accuracy/predictions_repeat.jsonl", True, lambda i: (INCIDENT_DIR / i / "logs.txt").read_text()),
    "masked_words": ("cause_masking/predictions_masked_words.jsonl", True, masked_logs("words")),
    "masked_lines": ("cause_masking/predictions_masked_lines.jsonl", True, masked_logs("lines")),
    "rag": ("baselines/rag.jsonl", False, None),
}


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def ground_truth(i: str) -> dict:
    return json.loads((INCIDENT_DIR / i / "ground_truth.json").read_text())


def incident_ids(synthetic_only: bool) -> list:
    ids = sorted(d.name for d in INCIDENT_DIR.glob("incident_*"))
    return [i for i in ids if not ground_truth(i).get("logs_available")] if synthetic_only else ids


def runtime(models: tuple) -> dict:
    """Ollama version and the digest of each model, as the server reports them now."""
    try:
        version = httpx.get(f"{HOST}/api/version", timeout=30).json()["version"]
        tags = {m["name"]: m["digest"] for m in httpx.get(f"{HOST}/api/tags", timeout=30).json()["models"]}
    except httpx.HTTPError as e:
        raise SystemExit(f"no answer from {HOST} ({type(e).__name__}); run the same command again to resume")
    return {"ollama": version, **{m: tags.get(m) or tags[f"{m}:latest"] for m in models}}


def load(rel: str, name: str):
    """Import a script by path under its own name: several experiments ship a run_experiment.py."""
    path = RESEARCH / rel
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def pipeline_runner(log_file):
    """One pipeline run per incident; None when a model call failed."""
    accuracy = load("experiments/accuracy/run_experiment.py", "run_experiment")

    def run(i: str):
        gt = ground_truth(i)
        r = accuracy.run_logchain(log_file(i))
        if accuracy.pipeline_failed(r):
            return None, r["line"]
        broken = accuracy.parse_call_failures(r)
        if broken:
            return None, "; ".join(broken)
        return {"narrative": r["narrative"], "line": r["line"], "logs_available": bool(gt.get("logs_available")),
                "root_cause": gt.get("root_cause", ""), "parse_stats": r.get("parse_stats", {}),
                "parse_error_text": r.get("parse_error_text", []),
                **({"pipeline_error": r["error"]} if r.get("error") else {}),
                "settings": {"temperature": accuracy.CONFIG["temperature"], "seed": accuracy.CONFIG["random_seed"],
                             "parse_timeout": accuracy.CONFIG["parse_timeout"]}}, None

    return run, (accuracy.CONFIG["model"],)


def rag_runner(ids: list):
    """The retrieval re-articulation of baselines: same neighbours, same prompt, same model."""
    narrative = read_jsonl(RESULTS / SETS["gated"][0])
    lacking = [i for i in ids if i not in narrative]
    if lacking:
        raise SystemExit(f"{len(lacking)} incidents have no gated narrative yet ({lacking[0]} ...): run --set gated first")
    fs = load("experiments/baselines/fold_split_reanalysis.py", "fold_split_reanalysis")
    rx, incidents = fs.load()
    fs.OUT.mkdir(parents=True, exist_ok=True)
    if not (fs.OUT / "embeddings.npz").exists():
        fs.phase_embed()                      # embeddings, and the check against the recorded neighbours
    neighbour = fs.neighbours()
    errors = (rx.ollama.ResponseError, httpx.TransportError, OSError)

    def run(i: str):
        nbr = neighbour[i]
        try:
            text = rx.refine_with_rag(narrative[i]["narrative"], incidents[i]["logs"],
                                      f"Similar Past Incident:\n{fs.kb_doc(incidents[nbr['loo']])}")
        except errors as e:
            return None, f"{type(e).__name__}: {e}"
        return {"rag_pred": text, "neighbor_id": nbr["loo"], "retrieval_distance": round(nbr["loo_dist"], 4)}, None

    return run, (rx.CONFIG["model"], "nomic-embed-text")


def write_set(name: str) -> int:
    rel, synthetic_only, log_file = SETS[name]
    ids = incident_ids(synthetic_only)
    assert len(ids) == (200 if synthetic_only else 250), f"{len(ids)} incidents for {name}"
    if os.environ.get("SMOKE_TEST"):
        ids = ids[:int(os.environ["SMOKE_TEST"])]
    absent = []
    for i in ids if log_file else []:
        try:
            log_file(i)
        except (OSError, KeyError):
            absent.append(i)
    if absent:
        raise SystemExit(f"{len(absent)} logs are missing under {RESULTS}, for example {absent[0]}")

    out = RESULTS / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    failures = out.with_name(out.stem + "_failures.jsonl")
    done = read_jsonl(out)
    run, models = rag_runner(ids) if name == "rag" else pipeline_runner(log_file)
    start = runtime(models)
    written = {json.dumps(r["runtime"], sort_keys=True) for r in done.values()}
    if written - {json.dumps(start, sort_keys=True)}:
        raise SystemExit(f"{out} was written by another runtime: {sorted(written)}; now {start}. "
                         f"One file, one runtime: move the file aside and start it again.")
    todo = [i for i in ids if i not in done]
    print(f"{name}: {len(ids)} incidents, {len(done)} stored, {len(todo)} to run; host {HOST}; runtime {start}", flush=True)

    streak = 0
    with open(out, "a") as fh:
        for n, i in enumerate(todo, 1):
            t0 = time.time()
            row, error = run(i)
            now = runtime(models)
            if now != start:
                raise SystemExit(f"the runtime changed during {i}: {start} -> {now}. Nothing written for it; "
                                 f"{len(read_jsonl(out))} rows stored under the first runtime.")
            stamp = {"elapsed_s": round(time.time() - t0, 1), "date": datetime.now().isoformat(timespec="seconds")}
            if row is None:
                streak += 1
                with open(failures, "a") as bad:
                    bad.write(json.dumps({"id": i, "error": error, **stamp}) + "\n")
                print(f"[{n}/{len(todo)}] {i}: a model call failed, not stored: {error[:160]}", flush=True)
                if streak >= MAX_CONSECUTIVE_FAILURES:
                    raise SystemExit(f"{streak} incidents in a row failed: is the model endpoint up? "
                                     f"Run the same command again to resume.")
                continue
            streak = 0
            fh.write(json.dumps({"id": i, **row, **stamp, "runtime": start}) + "\n")
            fh.flush()
            text = row.get("narrative", row.get("rag_pred"))
            print(f"[{n}/{len(todo)}] {i} ({stamp['elapsed_s']} s): {text[:90]!r}", flush=True)

    missing = [i for i in ids if i not in read_jsonl(out)]
    print(f"{name}: {len(ids) - len(missing)} of {len(ids)} stored in {out}; runtime at the end {runtime(models)}")
    if missing:
        print(f"missing: {missing[:10]}{' ...' if len(missing) > 10 else ''} (errors in {failures.name}). "
              f"Run the same command again; for a parser timeout raise PARSE_TIMEOUT (seconds, default 180).")
    return len(missing)


def self_check():
    """Which parse errors count as a failed model call (no model is called)."""
    accuracy = load("experiments/accuracy/run_experiment.py", "run_experiment")
    timeout = "batch 3 (line 33): LLM parse failed (ReadTimeout: )"
    reply = "batch 1 (line 1): LLM parse failed (JSONDecodeError: Expecting value: line 1 column 1 (char 0))"
    other = ["line 4: LLM item unusable; regex fallback used", "deterministic backfill recovered 2 line(s)/block(s)"]
    assert accuracy.parse_call_failures({"parse_error_text": [timeout, reply, *other]}) == [timeout]
    assert accuracy.parse_call_failures({"parse_error_text": [reply, *other]}) == []
    assert accuracy.parse_call_failures({"line": "LogChain failed: x", "failed": True}) == []
    assert len(incident_ids(False)) == 250 and len(incident_ids(True)) == 200
    assert all(SETS["leaky"][2](i) for i in incident_ids(True))
    print("self-check passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--set", choices=list(SETS))
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    if args.self_check:
        return self_check()
    if not args.set:
        ap.error("--set is required")
    if not os.environ.get("RESULTS_DIR"):
        raise SystemExit("set RESULTS_DIR to the results folder of this run; nothing is written into a results folder by default")
    sys.exit(1 if write_set(args.set) else 0)


if __name__ == "__main__":
    main()
