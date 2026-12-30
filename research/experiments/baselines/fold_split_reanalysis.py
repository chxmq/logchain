#!/usr/bin/env python3
"""
Does the RAG effect depend on the retrieval protocol?

run_conditions.py retrieves leave-one-out (LOO) over all 250 incidents.  This
re-runs the same corpus under a 75/25 protocol as 4-fold cross-validation:
incidents are split into four folds (seed 42) and each incident retrieves
only from the OTHER three folds (a 75% knowledge base it is not part of), so
every incident is still tested once.

Only incidents whose top-1 neighbour changes need new generations: when the
LOO neighbour already lies outside the incident's fold, retrieval, prompt and
prediction are identical and the recorded RAG output is reused.  For changed
incidents both the 4-fold prediction AND a fresh LOO prediction are generated
in this session, so any drift from re-running generation on different
hardware is measured rather than confounded with the protocol.

Retrieval reproduces run_conditions.py exactly: query "Incident logs: " +
logs[:500], KB documents "Category/Root Cause/Analysis", nomic-embed-text
embeddings, squared-L2 distance (ChromaDB default); rankings are checked
against the recorded LOO neighbours first.

Phases (resumable; results/baselines/fold_split/, or the same folder under RESULTS_DIR):
  embed     embeddings + ranking check        OLLAMA_HOST (nomic-embed-text)
  gen       RAG re-articulation, changed ids  OLLAMA_HOST (llama3.2:3b)
  judge     score new predictions             --judge claude|qwen|llama
  agg       LOO vs 4-fold RAG effect -> fold_split.json
"""

import argparse
import json
import os
import random
import statistics
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
COND = RESULTS / "baselines"
OUT = COND / "fold_split"
PIPE_JUDGED = RESULTS / "accuracy" / "judgments.jsonl"
PIPE_PRED = RESULTS / "accuracy" / "predictions.jsonl"
SEED = 42
FOLDS = 4
JUDGES = ("claude", "llama", "qwen")


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def recorded_neighbours(ids: list) -> dict:
    """The recorded leave-one-out neighbour and distance of every incident: from this results
    folder (rag.jsonl, else generations.jsonl) once it holds them all, else from the committed one."""
    for path in (COND / "rag.jsonl", COND / "generations.jsonl", RESEARCH / "results" / "baselines" / "generations.jsonl"):
        rows = read_jsonl(path)
        if all(i in rows for i in ids):
            return rows
    raise SystemExit("no file records a neighbour for every incident")


def load():
    sys.path.insert(0, str(HERE))
    import run_experiment as rx  # load_incidents / refine_with_rag, as run_conditions uses them
    incidents = {inc["id"]: inc for inc in rx.load_incidents()}
    return rx, incidents


def kb_doc(case: dict) -> str:
    return f"Category: {case['category']}\nRoot Cause: {case['root_cause']}\nAnalysis: {case['postmortem']}"


def folds(ids: list) -> dict:
    order = sorted(ids)
    random.Random(SEED).shuffle(order)
    return {i: k % FOLDS for k, i in enumerate(order)}


def phase_embed():
    sys.path.insert(0, str(RESEARCH.parent / "app" / "backend"))
    from app.database import OllamaEmbeddingFunction
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    ef = OllamaEmbeddingFunction(model_name="nomic-embed-text", url=f"{host}/api/embeddings")
    _, incidents = load()
    ids = sorted(incidents)
    docs = np.array(ef([kb_doc(incidents[i]) for i in ids]))
    queries = np.array(ef([f"Incident logs: {incidents[i]['logs'][:500]}" for i in ids]))
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez(OUT / "embeddings.npz", ids=np.array(ids), docs=docs, queries=queries)
    d = ((queries[:, None, :] - docs[None, :, :]) ** 2).sum(-1)
    np.fill_diagonal(d, np.inf)
    recorded = recorded_neighbours(ids)
    match = sum(ids[int(d[k].argmin())] == recorded[i]["neighbor_id"] for k, i in enumerate(ids))
    dist_err = [abs(float(d[k].min()) - recorded[i]["retrieval_distance"]) for k, i in enumerate(ids)
                if recorded[i].get("retrieval_distance") is not None]
    check = {"loo_top1_matches_recorded": match, "n": len(ids),
             "median_abs_distance_error": round(statistics.median(dist_err), 4)}
    (OUT / "ranking_check.json").write_text(json.dumps(check, indent=2))
    print(check)


def ranking():
    z = np.load(OUT / "embeddings.npz")
    ids = [str(x) for x in z["ids"]]
    d = ((z["queries"][:, None, :] - z["docs"][None, :, :]) ** 2).sum(-1)
    np.fill_diagonal(d, np.inf)
    return ids, d


def neighbours() -> dict:
    ids, d = ranking()
    fold = folds(ids)
    out = {}
    for k, i in enumerate(ids):
        allowed = [m for m, j in enumerate(ids) if fold[j] != fold[i]]
        best = min(allowed, key=lambda m: d[k, m])
        out[i] = {"fold": fold[i], "loo": ids[int(d[k].argmin())], "fold_nbr": ids[best],
                  "loo_dist": float(d[k].min()), "fold_dist": float(d[k, best])}
    return out


def phase_gen():
    rx, incidents = load()
    rx.CONFIG["ollama_host"] = os.environ.get("OLLAMA_HOST", rx.CONFIG["ollama_host"])
    narratives = {i: r.get("narrative", "") for i, r in read_jsonl(PIPE_PRED).items()}
    nb = neighbours()
    recorded = recorded_neighbours(sorted(nb))
    out = OUT / "generations.jsonl"
    done = read_jsonl(out)
    changed = [i for i, n in sorted(nb.items()) if n["fold_nbr"] != recorded[i]["neighbor_id"]]
    print(f"{len(changed)} of {len(nb)} incidents change neighbour under 4-fold")
    with open(out, "a") as fh:
        for i in changed:
            if i in done:
                continue
            logs = incidents[i]["logs"]
            rec = {"id": i, "loo_nbr": recorded[i]["neighbor_id"], "fold_nbr": nb[i]["fold_nbr"],
                   "fold_dist": round(nb[i]["fold_dist"], 4)}
            for arm, nbr in (("loo_local", rec["loo_nbr"]), ("fold", rec["fold_nbr"])):
                ctx = f"Similar Past Incident:\n{kb_doc(incidents[nbr])}"
                rec[arm] = rx.refine_with_rag(narratives.get(i, ""), logs, ctx)
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"{i}: loo {rec['loo_nbr']} -> fold {rec['fold_nbr']}", flush=True)


def phase_judge(judge_name: str):
    sys.path.insert(0, str(RESEARCH / "experiments" / "positive_control"))
    from run_multi_judge import make_judge
    _, incidents = load()
    gens = read_jsonl(OUT / "generations.jsonl")
    out = OUT / f"judged_{judge_name}.jsonl"
    done = read_jsonl(out)
    judge = make_judge(judge_name)
    with open(out, "a") as fh:
        for i in sorted(gens):
            if i in done and all(done[i].get(arm) is not None for arm in ("loo_local", "fold")):
                continue                      # unscored (outage) records are retried
            truth = incidents[i]["root_cause"]
            rec, models = {"id": i}, set()
            for arm in ("loo_local", "fold"):
                judge.last_model = None
                rec[arm] = judge.score(gens[i][arm], truth)
                models.add(judge.last_model)
            rec["judge_model"] = "|".join(sorted(str(m) for m in models if m)) or None   # as the responses named it
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(f"{judge_name} {i}: loo_local={rec['loo_local']} fold={rec['fold']}", flush=True)


def phase_agg():
    from scipy.stats import wilcoxon
    pipe = read_jsonl(PIPE_JUDGED)
    nb = neighbours()
    gens = read_jsonl(OUT / "generations.jsonl")
    ids = sorted(nb)
    report = {"folds": FOLDS, "seed": SEED, "n": len(ids),
              "changed_neighbour": len(gens),
              "ranking_check": json.loads((OUT / "ranking_check.json").read_text()), "by_judge": {}}
    for j in JUDGES:
        orig = read_jsonl(COND / f"judged_{j}.jsonl")
        new = read_jsonl(OUT / f"judged_{j}.jsonl")
        loo, fold, drift = [], [], []
        for i in ids:
            p = pipe.get(i, {}).get(j)
            r_loo = orig.get(i, {}).get("rag")
            if p is None or r_loo is None:
                continue
            if i in gens:
                if i not in new or new[i].get("fold") is None or new[i].get("loo_local") is None:
                    continue
                r_fold = new[i]["fold"]
                drift.append(new[i]["loo_local"] - r_loo)
            else:
                r_fold = r_loo
            loo.append(r_loo - p)
            fold.append(r_fold - p)
        if not loo:
            continue

        def w(x):
            nz = [v for v in (round(v, 6) for v in x) if v]      # rounded, so that equal differences tie
            return float(f"{wilcoxon(nz).pvalue:.3g}") if len(nz) > 1 else None

        report["by_judge"][j] = {
            "n": len(loo),
            "rag_minus_pipe_loo": round(statistics.mean(loo), 6), "p_loo": w(loo),
            "rag_minus_pipe_4fold": round(statistics.mean(fold), 6), "p_4fold": w(fold),
            "changed_n": len(drift),
            "regeneration_drift_loo_local_minus_recorded": round(statistics.mean(drift), 6) if drift else None,
        }
    (OUT / "fold_split.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", required=True, choices=["embed", "gen", "judge", "agg"])
    ap.add_argument("--judge", choices=["claude", "qwen", "llama"])
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    {"embed": phase_embed, "gen": phase_gen, "agg": phase_agg}.get(
        args.phase, lambda: phase_judge(args.judge))()


if __name__ == "__main__":
    main()
