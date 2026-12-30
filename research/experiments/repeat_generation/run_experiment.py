#!/usr/bin/env python3
"""
Repeated generation: does the leaky-minus-gated gap depend on one draw of the leaky logs?

The leaky logs were generated once, at temperature 0.7.  Here the same writer writes three
new ones for each of the 50 incidents of the withheld-cause control, from the prompt that
wrote the stored log.  Every new log is kept as it comes.  PLAN.md, written before the run,
says how each outcome is read.

Steps (outputs in results/repeat_generation/, or under RESULTS_DIR):
  prompts     prompts.jsonl         the prompt of each stored log, rebuilt from the commit that added it (needs
                                    the full git history; the file is released, so this step can be skipped)
  logs        logs.jsonl            150 new logs            OLLAMA_HOST (llama3.2:3b, temperature 0.7, seeds 1 to 3)
  narratives  narratives.jsonl      the unchanged pipeline  OLLAMA_HOST (llama3.2:3b, temperature 0)
  judge       judged_<judge>.jsonl  stored leaky, new 1 to 3 and gated in one session per judge; needs
                                    ANTHROPIC_API_KEY, or LLAMA_HOST or QWEN_HOST
  agg         repeat_generation.json

Usage:
  python run_experiment.py --phase prompts|logs|narratives|judge|agg [--judge claude|llama|qwen] [--shard K/N]
  python run_experiment.py --self-check
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

RESEARCH = Path(__file__).resolve().parents[2]
STORED = RESEARCH / "results"
os.environ.setdefault("RESULTS_DIR", str(STORED))        # the shared tools read it when they are imported
OUT = Path(os.environ["RESULTS_DIR"]) / "repeat_generation"
INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
sys.path.insert(0, str(RESEARCH / "tools"))
from check_log_leakage import leakage_ratio  # noqa: E402

MODEL, TEMPERATURE, DRAWS = "llama3.2:3b", 0.7, (1, 2, 3)
JUDGES = ("claude", "llama", "qwen")
SEED = 42
BOOT_N = 10_000
# The commits that added the 200 leaky logs, oldest first: folder at that commit, name of the log, and which prompt.
COMMITS = (("28b0564", "data/real_incidents", "logs.txt", "whole_summary"),
           ("d7b8116", "data/real_incidents", "logs.txt", "first_500"),
           ("c93b2fd", "research/data/real_incidents", "logs_leaky_v1.txt", "first_500"))


def build_prompt(kind: str, meta: dict, truth: dict, postmortem: str) -> str:
    import generate_leaky as gl
    return gl.whole_summary_prompt(meta, truth, postmortem) if kind == "whole_summary" else gl.leaky_prompt(truth, postmortem)


def read_rows(path: Path, key=lambda r: r["id"]) -> dict:
    return {key(r): r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())} if path.exists() else {}


def ids() -> list:
    out = sorted(read_rows(STORED / "withheld_cause" / "narratives.jsonl"))
    assert len(out) == 50, len(out)
    return out


def draws() -> list:
    return [(i, d) for i in ids() for d in DRAWS]        # by incident, so that a stopped run stays balanced


def phase_prompts():
    git = lambda *a: subprocess.run(["git", "-C", str(RESEARCH), *a], capture_output=True, text=True, check=False)
    rows = []
    for i in ids():
        stored = (INCIDENT_DIR / i / "logs_leaky.txt").read_text().strip()
        for commit, folder, log, prompt in COMMITS:
            show = lambda f: git("show", f"{commit}:{folder}/{i}/{f}").stdout
            if show(log).strip() == stored:
                meta, truth = json.loads(show("metadata.json")), json.loads(show("ground_truth.json"))
                rows.append({"id": i, "commit": commit, "kind": prompt, "prompt": build_prompt(prompt, meta, truth, show("postmortem.md"))})
                break
        else:
            raise SystemExit(f"{i}: the stored leaky log is in none of the three commits")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "prompts.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"{len(rows)} prompts:", {c[0]: sum(r["commit"] == c[0] for r in rows) for c in COMMITS})


def clean(text: str) -> str:
    """What the two writers did with an answer: strip it, and drop the fence lines when it starts with one."""
    text = text.strip()
    return "\n".join(text.split("\n")[1:-1]) if text.startswith("```") else text


def phase_logs():
    import ollama
    import write_narratives as wn
    prompt, out = read_rows(OUT / "prompts.jsonl"), OUT / "logs.jsonl"
    done, client, runtime = read_rows(out, lambda r: (r["id"], r["draw"])), ollama.Client(host=wn.HOST, timeout=600), wn.runtime((MODEL,))
    with open(out, "a") as fh:
        for i, d in draws():
            if (i, d) in done:
                continue
            answer = client.generate(model=MODEL, prompt=prompt[i]["prompt"], options={"temperature": TEMPERATURE, "seed": d})
            logs = clean(answer["response"])
            fh.write(json.dumps({"id": i, "draw": d, "logs": logs, "runtime": runtime}) + "\n")
            fh.flush()
            print(f"{i} draw {d}: {len(logs.splitlines())} lines", flush=True)


def phase_narratives():
    import write_narratives as wn
    logs, out = read_rows(OUT / "logs.jsonl", lambda r: (r["id"], r["draw"])), OUT / "narratives.jsonl"
    assert len(logs) == 150, f"{len(logs)} of 150 logs: run --phase logs first"
    now = {}
    run, models = wn.pipeline_runner(lambda i: logs[i, now["draw"]]["logs"])
    done, runtime, failed = read_rows(out, lambda r: (r["id"], r["draw"])), wn.runtime(models), 0
    with open(out, "a") as fh:
        for i, d in draws():
            if (i, d) in done:
                continue
            now["draw"], t0 = d, time.time()
            row, error = run(i)
            if row is None:
                failed += 1
                print(f"{i} draw {d}: a model call failed, not stored: {str(error)[:160]}", flush=True)
                continue
            fh.write(json.dumps({"id": i, "draw": d, **row, "elapsed_s": round(time.time() - t0, 1), "runtime": runtime}) + "\n")
            fh.flush()
            print(f"{i} draw {d} ({time.time() - t0:.0f} s): {row['narrative'][:80]!r}", flush=True)
    sys.exit(1 if failed else 0)


def texts() -> dict:
    new = read_rows(OUT / "narratives.jsonl", lambda r: (r["id"], r["draw"]))
    leaky, gated = read_rows(STORED / "positive_control" / "predictions.jsonl"), read_rows(STORED / "accuracy" / "predictions.jsonl")
    return {"leaky": lambda i: leaky[i]["narrative"], "gated": lambda i: gated[i]["narrative"],
            **{f"new_{d}": lambda i, d=d: new[i, d]["narrative"] for d in DRAWS}}


def phase_judge(judge: str = "claude", shard: str = "0/1"):
    import judge_tables as jt
    jt.TABLES["repeat_generation"] = (texts, ids, lambda j: OUT / f"judged_{j}.jsonl")
    sys.exit(jt.main(["--table", "repeat_generation", "--judge", judge, "--shard", shard]))


def analyse(s: dict, E: dict) -> dict:
    """s and E: arm -> values in the same incident order; the arms are leaky, new_1 to new_3 and gated."""
    s = {a: np.asarray(v, float) for a, v in s.items()}
    n = len(s["leaky"])
    idx = np.random.default_rng(SEED).integers(0, n, (BOOT_N, n))
    ci = lambda x: [round(float(v), 4) for v in np.percentile(x[idx].mean(1), [2.5, 97.5])]
    arms = ["leaky", *(f"new_{d}" for d in DRAWS)]
    out = {"n": n, "gated_mean": round(float(s["gated"].mean()), 4), "draws": {}}
    for a in arms:
        gap = s[a] - s["gated"]
        out["draws"][a] = {"E": round(float(np.mean(E[a])), 4), "mean": round(float(s[a].mean()), 4), "gap": round(float(gap.mean()), 4),
                           "gap_ci95": ci(gap), "ratio": round(float(s[a].mean() / s["gated"].mean()), 4)}
    every = np.stack([s[a] for a in arms])
    spread = float(np.sqrt(every.var(axis=0, ddof=1).mean()))
    out["sd_between_draws_of_one_incident"] = round(spread, 4)
    out["se_of_a_mean_over_200_from_the_draw"] = round(spread / 200 ** 0.5, 4)
    lo, hi = out["draws"]["leaky"]["gap_ci95"]
    new = [out["draws"][a] for a in arms[1:]]
    out["reading"] = ("depends on the draw" if any(d["gap_ci95"][0] <= 0 for d in new)
                      else "does not depend on one draw" if all(lo <= d["gap"] <= hi for d in new) else "holds in every draw, size varies")
    return out


def phase_agg():
    logs = read_rows(OUT / "logs.jsonl", lambda r: (r["id"], r["draw"]))
    arms, order = ["leaky", "gated", *(f"new_{d}" for d in DRAWS)], ids()
    cause = {i: json.loads((INCIDENT_DIR / i / "ground_truth.json").read_text())["root_cause"] for i in order}
    text = {"leaky": lambda i: (INCIDENT_DIR / i / "logs_leaky.txt").read_text(), "gated": lambda i: (INCIDENT_DIR / i / "logs.txt").read_text(),
            **{f"new_{d}": lambda i, d=d: logs[i, d]["logs"] for d in DRAWS}}
    E = {a: [leakage_ratio(cause[i], text[a](i)) for i in order] for a in arms}
    out = {"by_judge": {}}
    for j in JUDGES:
        judged = read_rows(OUT / f"judged_{j}.jsonl")
        if not judged:
            print(f"{j}: no scores, left out")
        gaps = [f"{i}/{a}" for i in order for a in arms if judged.get(i, {}).get(a) is None]
        if judged and gaps:
            raise SystemExit(f"{j}: {len(gaps)} texts are unscored, for example {gaps[:3]}: run --phase judge --judge {j} again")
        if judged:
            out["by_judge"][j] = analyse({a: [judged[i][a] for i in order] for a in arms}, E)
    if not out["by_judge"]:
        raise SystemExit("no judge has scored the answers: run --phase judge first")
    (OUT / "repeat_generation.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


def self_check():
    assert clean("```\na\nb\n```") == "a\nb" and clean(" a \n") == "a"
    assert len(draws()) == 150 and len(set(draws())) == 150
    flatline = {a: [0.5, 0.7] * 25 for a in ("leaky", "new_1", "new_2", "new_3")}
    E = {a: [0.5] * 50 for a in ("leaky", "gated", "new_1", "new_2", "new_3")}
    out = analyse({**flatline, "gated": [0.1] * 50}, E)
    assert out["reading"] == "does not depend on one draw" and out["sd_between_draws_of_one_incident"] == 0
    out = analyse({**flatline, "new_2": [0.1] * 50, "gated": [0.1] * 50}, E)
    assert out["reading"] == "depends on the draw", out
    out = analyse({**flatline, "new_2": [0.2, 0.3] * 25, "gated": [0.1] * 50}, E)
    assert out["reading"] == "holds in every draw, size varies", out
    print("self-check passed")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--phase", choices=["prompts", "logs", "narratives", "judge", "agg"])
    ap.add_argument("--judge", choices=JUDGES, default="claude")
    ap.add_argument("--shard", default="0/1", help="judge only: every N-th incident, so that N copies can share a server")
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    if args.self_check or not args.phase:
        self_check()
    elif args.phase == "judge":
        phase_judge(args.judge, args.shard)
    else:
        globals()[f"phase_{args.phase}"]()
