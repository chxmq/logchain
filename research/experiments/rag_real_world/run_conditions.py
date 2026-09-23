#!/usr/bin/env python3
"""
Conditions experiment v3 (Table 7) on the corrected, deterministic benchmark.

Corpus: 50 real + 200 synthetic = 250 incidents, every one with an honest
symptom-only logs.txt.  Three conditions:

  zero-shot : each judge's OWN model does RCA directly on the raw honest logs
              (gpt-4o-mini, llama-3.3-70b, qwen3:32b).  Each zero-shot
              prediction is then cross-judged by ALL 3 judges.
  pipeline  : the deterministic LogChain narrative (llama3.2:3b).  REUSED from
              research/results/frozen_predictions_250 (predictions + judged); never
              regenerated or re-judged here.
  rag       : the pipeline narrative re-articulated with a leave-one-out
              retrieved neighbour (top-1 over the other 249 postmortems,
              self-excluded by id), then cross-judged by all 3 judges.

Everything deterministic: temperature 0 everywhere, seed 42 on all ollama
generation/judging (API judges use temp 0; OpenAI/Groq do not expose a
reliable seed, matching the original run_experiment.py).

Reuses the machinery in run_experiment.py (JudgeClient, load_incidents,
setup_vector_db, refine_with_rag, prompts).

Resumability
------------
Three phases, each independently resumable:
  1) GEN   -> generations.jsonl   (zero-shot x3 + rag text per incident)
  2) JUDGE -> judged_<judge>.jsonl (per-judge, checkpoint every incident)
  3) AGG   -> table7_conditions.json + table7_conditions_summary.txt

Key-exhaustion rule (user monitors keys): checkpoint after EVERY incident.
If OpenAI or Groq returns quota/auth/429/insufficient_quota that survives one
brief retry, STOP that arm, save progress, print
"OPENAI/GROQ KEY EXHAUSTED at N", and move on.  No loop-retry, no fabrication.
"""

import os
import re
import sys
import json
import time
import argparse
import statistics
from pathlib import Path
from datetime import datetime

# --- import the existing machinery (must set env BEFORE this import) ---
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_experiment as rx  # noqa: E402  (relies on env set by launcher)

try:
    from scipy.stats import wilcoxon  # noqa: E402
    HAVE_SCIPY = True
except Exception:
    HAVE_SCIPY = False

# ----------------------------------------------------------------------
PROJECT = HERE.parents[1]                       # research/  (…/research/experiments/rag_real_world)
NIGHT = PROJECT / "results" / "frozen_predictions_250"
PRED_FILE = NIGHT / "predictions.jsonl"  # pipeline narratives (reuse)
JUDGED_PIPE = NIGHT / "judgments.jsonl"     # pipeline judge scores (reuse)

OUT_DIR = Path(os.environ.get("CONDITIONS_OUT", str(PROJECT / "results" / "conditions")))
OUT_DIR.mkdir(parents=True, exist_ok=True)
GEN_FILE = OUT_DIR / "generations.jsonl"
TABLE_FILE = OUT_DIR / "table7_conditions.json"
SUMMARY_FILE = OUT_DIR / "table7_conditions_summary.txt"

JUDGES = ["gpt", "groq", "qwen"]                 # cross-judge everything
MODELS = ["gpt", "groq", "qwen"]                 # zero-shot generators
# pacing (seconds) to stay under provider rate limits during a long run
PACE = {"gpt": 0.2, "groq": 2.2, "qwen": 0.0}

EXHAUST = ["insufficient_quota", "quota", "rate limit", "rate_limit",
           "429", "invalid_api_key", "incorrect api key", "401", "403",
           "authentication", "unauthorized", "exceeded", "billing"]

ZS_PROMPT = (
    "Analyze these incident logs and identify the most likely root cause.\n\n"
    "Logs:\n{logs}\n\n"
    "Respond with 1-3 sentences describing the root cause only:"
)
SCORE_PROMPT = (
    "Compare these two root cause descriptions and rate their similarity "
    "from 0.0 to 1.0.\n\nGround Truth: {gt}\nPrediction: {pred}\n\n"
    "Respond with ONLY a number between 0.0 and 1.0:"
)


def log(msg):
    print(msg, flush=True)


def is_exhaustion(e) -> bool:
    m = str(e).lower()
    return any(k in m for k in EXHAUST)


def read_jsonl(path):
    out = {}
    if Path(path).exists():
        for raw in Path(path).read_text().splitlines():
            try:
                r = json.loads(raw)
                out[r["id"]] = r
            except Exception:
                continue
    return out


# ---------------------------------------------------------------------------
# GENERATION (zero-shot x3 + rag) -- judge-independent, cached once
# ---------------------------------------------------------------------------
def gen_zero(judge, logs):
    """Return (text, status). status in {ok, exhausted, error}."""
    prompt = ZS_PROMPT.format(logs=logs)
    jt = judge.judge_config["type"]
    model = judge.judge_config["model"]
    for attempt in range(2):
        try:
            if jt == "ollama":
                r = judge.client.generate(
                    model=model, prompt=prompt,
                    options={"temperature": 0.0, "seed": rx.CONFIG["random_seed"]},
                )
                t = re.sub(r"<think>.*?</think>", "", r.response, flags=re.DOTALL).strip()
                return t, "ok"
            r = judge.client.chat.completions.create(
                model=model, messages=[{"role": "user", "content": prompt}],
                temperature=0.0, max_tokens=200,
            )
            return (r.choices[0].message.content or "").strip(), "ok"
        except Exception as e:
            if is_exhaustion(e):
                if attempt == 0:
                    time.sleep(8)
                    continue
                return "", "exhausted"
            if attempt == 0:
                time.sleep(3)
                continue
            log(f"    gen error ({judge.judge_name}): {e}")
            return "", "error"
    return "", "error"


def run_generation(incidents, narratives):
    log("=" * 70)
    log("PHASE 1: GENERATION (zero-shot x3 + rag)")
    log("=" * 70)

    # Build the LOO knowledge base once (all 250 indexed; self-excluded at query)
    vdb = rx.setup_vector_db(incidents)

    # generator clients (reuse JudgeClient.predict machinery / clients)
    gens = {}
    gen_stopped = set()
    for m in MODELS:
        try:
            gens[m] = rx.JudgeClient(m)
        except Exception as e:
            log(f"  generator {m} unavailable: {e}")
            gen_stopped.add(m)

    done = read_jsonl(GEN_FILE)
    log(f"  resuming generation: {len(done)}/{len(incidents)} already done")

    with open(GEN_FILE, "a") as fh:
        for i, inc in enumerate(incidents):
            iid = inc["id"]
            if iid in done:
                continue
            logs = inc["logs"]
            rec = {"id": iid}

            # zero-shot from each model
            for m in MODELS:
                if m in gen_stopped or m not in gens:
                    rec[f"zero_{m}"] = ""
                    continue
                txt, st = gen_zero(gens[m], logs)
                rec[f"zero_{m}"] = txt
                if st == "exhausted":
                    log(f"  {'OPENAI' if m == 'gpt' else m.upper()} KEY EXHAUSTED at {i+1} (zero-shot generation)")
                    gen_stopped.add(m)
                if PACE.get(m):
                    time.sleep(PACE[m])

            # RAG: retrieve LOO neighbour, re-articulate the pipeline narrative
            try:
                query = f"Incident logs: {logs[:500]}"
                # Embed the query ourselves (Modal nomic-embed) and query the
                # write collection with query_embeddings.  Going through
                # get_collection()/query_texts attaches a second embedding
                # function and current ChromaDB rejects the EF mismatch.
                qemb = vdb.ef([query])
                res = vdb._get_write_collection().query(
                    query_embeddings=qemb, n_results=2,
                    include=["documents", "distances"],
                )
                ids = (res.get("ids") or [[]])[0]
                docs = (res.get("documents") or [[]])[0]
                dists = (res.get("distances") or [[]])[0]
                keep = [k for k, rid in enumerate(ids) if rid != iid]
                docs = [docs[k] for k in keep]
                dists = [dists[k] for k in keep]
                nbr_id = [ids[k] for k in keep][0] if keep else None
                rag_ctx = f"Similar Past Incident:\n{docs[0]}" if docs else ""
                dist = round(float(dists[0]), 4) if dists else None
                base = narratives.get(iid, "")
                # chain_text := honest logs (same evidence the pipeline consumed;
                # the parsed causal chain was not cached with the narratives, and
                # re-running the parser is exactly the pipeline cost we reuse to
                # avoid).  RAG thus = pipeline narrative + raw evidence + neighbour.
                rag_pred = rx.refine_with_rag(base, logs, rag_ctx) if rag_ctx else base
            except Exception as e:
                log(f"  rag error {iid}: {e}")
                rag_pred, dist, nbr_id = narratives.get(iid, ""), None, None

            rec["rag_pred"] = rag_pred or ""
            rec["retrieval_distance"] = dist
            rec["neighbor_id"] = nbr_id
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            if (i + 1) % 10 == 0 or i < 3:
                log(f"  [{i+1}/{len(incidents)}] {iid} "
                    f"zg={len(rec['zero_gpt'])} zq={len(rec['zero_groq'])} "
                    f"zw={len(rec['zero_qwen'])} rag={len(rec['rag_pred'])} d={dist}")

    # cleanup temp chroma
    try:
        if rx.EXP_CHROMA_DIR.exists():
            import shutil
            shutil.rmtree(rx.EXP_CHROMA_DIR)
    except Exception:
        pass
    log("PHASE 1 complete.")


# ---------------------------------------------------------------------------
# JUDGING (per judge, cross-scoring zero_x3 + rag) -- resumable, key-aware
# ---------------------------------------------------------------------------
def score_one(judge, pred, gt):
    """Return (score|None, status). status in {ok, empty, exhausted, error}."""
    if not pred or len(pred.strip()) < 5:
        return None, "empty"   # infra/empty -> unscored (NOT zero)
    prompt = SCORE_PROMPT.format(gt=gt, pred=pred)
    for attempt in range(2):
        try:
            s = judge._call_judge(prompt)
            if s is not None:
                return round(min(1.0, max(0.0, s)), 3), "ok"
            if attempt == 0:
                time.sleep(1)
                continue
            return None, "error"
        except Exception as e:
            if is_exhaustion(e):
                if attempt == 0:
                    time.sleep(10)
                    continue
                return None, "exhausted"
            if attempt == 0:
                time.sleep(3)
                continue
            log(f"    judge error ({judge.judge_name}): {e}")
            return None, "error"
    return None, "error"


def run_judging(incidents, gens):
    log("=" * 70)
    log("PHASE 2: JUDGING (cross-judge zero-shot x3 + rag)")
    log("=" * 70)
    gt = {inc["id"]: inc["root_cause"] for inc in incidents}

    for jname in JUDGES:
        out = OUT_DIR / f"judged_{jname}.jsonl"
        done = read_jsonl(out)
        if len(done) >= len(incidents):
            log(f"[{jname}] already complete ({len(done)}). skipping.")
            continue
        try:
            judge = rx.JudgeClient(jname)
        except Exception as e:
            log(f"[{jname}] init failed: {e}")
            continue
        log(f"[{jname}] resuming: {len(done)}/{len(incidents)} scored")
        stopped = False
        pace = PACE.get(jname, 0.0)
        with open(out, "a") as fh:
            for i, inc in enumerate(incidents):
                iid = inc["id"]
                if iid in done:
                    continue
                g = gens.get(iid)
                if not g:
                    continue
                g_gt = gt[iid]
                rec = {"id": iid}
                # diagonal first (this judge scoring its own model), then rag,
                # then the two off-diagonal zero-shots -> maximise captured
                # data if exhaustion hits mid-incident.
                order = [("zero_" + jname, g.get("zero_" + jname, ""))]
                order.append(("rag", g.get("rag_pred", "")))
                for m in MODELS:
                    if m != jname:
                        order.append(("zero_" + m, g.get("zero_" + m, "")))
                for field, pred in order:
                    if stopped:
                        rec[field] = None
                        continue
                    s, st = score_one(judge, pred, g_gt)
                    rec[field] = s
                    if st == "exhausted":
                        prov = "OPENAI" if jname == "gpt" else jname.upper()
                        log(f"  {prov} KEY EXHAUSTED at {i+1} (judging). Saving + stopping arm.")
                        stopped = True
                    if pace:
                        time.sleep(pace)
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                if (i + 1) % 10 == 0 or i < 3:
                    log(f"  [{jname} {i+1}/{len(incidents)}] {iid} "
                        f"diag={rec.get('zero_'+jname)} rag={rec.get('rag')}")
                if stopped:
                    break
        log(f"[{jname}] arm finished ({'STOPPED-exhausted' if stopped else 'complete'}).")
    log("PHASE 2 complete.")


# ---------------------------------------------------------------------------
# AGGREGATION -> Table 7 + deltas + Wilcoxon
# ---------------------------------------------------------------------------
def _wilcox(deltas):
    d = [x for x in deltas if x is not None]
    nz = [x for x in d if x != 0]
    if not HAVE_SCIPY or len(nz) < 1:
        return {"n": len(d), "n_nonzero": len(nz), "p": None,
                "mean_delta": round(statistics.mean(d), 4) if d else None}
    try:
        stat, p = wilcoxon([x for x in d if x != 0])
    except Exception:
        stat, p = None, None
    import random
    rng = random.Random(42)
    boots = sorted(statistics.mean(rng.choices(d, k=len(d))) for _ in range(10_000))
    return {"n": len(d), "n_nonzero": len(nz),
            "p": (float(f"{float(p):.3g}") if p is not None else None),
            "mean_delta": round(statistics.mean(d), 4) if d else None,
            "ci95_bootstrap": [round(boots[249], 3), round(boots[9749], 3)]}


def run_aggregate(incidents):
    log("=" * 70)
    log("PHASE 3: AGGREGATION")
    log("=" * 70)
    pipe = read_jsonl(JUDGED_PIPE)                 # {id: {gpt,groq,qwen}}
    judged = {j: read_jsonl(OUT_DIR / f"judged_{j}.jsonl") for j in JUDGES}
    gens = read_jsonl(GEN_FILE)
    ids = [inc["id"] for inc in incidents]

    # A generation that never happened (e.g. 134 Llama-70B zero-shot calls lost
    # to Groq rate limits) is UNSCORED, not wrong: some judged rows carry a 0.0
    # for an empty prediction, so gate every score on its generation existing.
    gen_key = {"rag": "rag_pred", **{"zero_" + m: "zero_" + m for m in MODELS}}
    for j in JUDGES:
        for i, row in judged[j].items():
            for cell, gk in gen_key.items():
                if not (gens.get(i, {}).get(gk) or "").strip():
                    row[cell] = None

    result = {
        "generated": datetime.now().isoformat(),
        "n_incidents": len(ids),
        "corpus": "50 real + 200 synthetic = 250 (honest symptom-only logs)",
        "deterministic": "temp 0 everywhere; seed 42 on ollama gen/judge",
        "pipeline_source": str(JUDGED_PIPE),
        "note_zero_shot": "per-judge zero-shot mean = judge scoring its OWN "
                          "model's prediction (diagonal). Full 3x3 cross-judge "
                          "matrix in 'zero_shot_cross'.",
        "note_rag_chain": "RAG re-articulation grounded on honest logs as "
                          "evidence (parsed chain not cached; parser not rerun).",
        "per_judge": {}, "zero_shot_cross": {}, "deltas": {},
    }

    # per-judge condition means (zero=diagonal, pipe=cache, rag)
    for j in JUDGES:
        jd = judged[j]
        zero = [jd[i]["zero_" + j] for i in ids if i in jd and jd[i].get("zero_" + j) is not None]
        rag = [jd[i]["rag"] for i in ids if i in jd and jd[i].get("rag") is not None]
        pip = [pipe[i][j] for i in ids if i in pipe and pipe[i].get(j) is not None]
        result["per_judge"][j] = {
            "zero_shot_mean": round(statistics.mean(zero), 4) if zero else None,
            "zero_shot_n": len(zero),
            "pipeline_mean": round(statistics.mean(pip), 4) if pip else None,
            "pipeline_n": len(pip),
            "rag_mean": round(statistics.mean(rag), 4) if rag else None,
            "rag_n": len(rag),
        }

    # full 3x3 cross-judge zero-shot matrix (judge j scoring model m)
    for j in JUDGES:
        jd = judged[j]
        row = {}
        for m in MODELS:
            vals = [jd[i]["zero_" + m] for i in ids
                    if i in jd and jd[i].get("zero_" + m) is not None]
            row[m] = {"mean": round(statistics.mean(vals), 4) if vals else None,
                      "n": len(vals)}
        result["zero_shot_cross"][j] = row

    # pooled per-incident parity delta (zero_shot - pipeline), across judges
    pooled_zp, pooled_rp = [], []
    per_judge_rag_delta = {}
    for j in JUDGES:
        jd = judged[j]
        jz, jr = [], []
        for i in ids:
            if i in pipe and pipe[i].get(j) is not None:
                p = pipe[i][j]
                if i in jd and jd[i].get("zero_" + j) is not None:
                    pooled_zp.append(jd[i]["zero_" + j] - p)
                    jz.append(jd[i]["zero_" + j] - p)
                if i in jd and jd[i].get("rag") is not None:
                    pooled_rp.append(jd[i]["rag"] - p)
                    jr.append(jd[i]["rag"] - p)
        per_judge_rag_delta[j] = _wilcox(jr)
        result["per_judge"][j]["parity_delta_zero_minus_pipe"] = _wilcox(jz)

    # Headline pooling: ONE delta per incident (mean over the judges that
    # scored both arms), so the Wilcoxon sees independent units.
    def per_incident_zero(judges=JUDGES, subset=None):
        out = []
        for i in (subset or ids):
            ds = [judged[j][i]["zero_" + j] - pipe[i][j] for j in judges
                  if pipe.get(i, {}).get(j) is not None
                  and judged[j].get(i, {}).get("zero_" + j) is not None]
            if ds:
                out.append(statistics.mean(ds))
        return out

    rag_per_incident = []
    for i in ids:
        ds = [judged[j][i]["rag"] - pipe[i][j] for j in JUDGES
              if pipe.get(i, {}).get(j) is not None and judged[j].get(i, {}).get("rag") is not None]
        if ds:
            rag_per_incident.append(statistics.mean(ds))

    result["deltas"] = {
        "pooled_zero_minus_pipe": _wilcox(per_incident_zero()),
        "pooled_rag_minus_pipe": _wilcox(rag_per_incident),
        "pooled_zero_minus_pipe_per_judgment": _wilcox(pooled_zp),
        "pooled_rag_minus_pipe_per_judgment": _wilcox(pooled_rp),
        "per_judge_rag_minus_pipe": per_judge_rag_delta,
    }

    # The Llama-70B zero-shot arm stopped at the Groq rate limit, so its scored
    # incidents are a contiguous id prefix, not a random subset.  Report how that
    # subset differs and the parity restricted to full-coverage judges.
    llama_ids = [i for i in ids if judged["groq"].get(i, {}).get("zero_groq") is not None]
    rest = [i for i in ids if i not in set(llama_ids)]
    diag = {"llama_zero_scored_ids": [llama_ids[0], llama_ids[-1]] if llama_ids else None,
            "n_scored": len(llama_ids), "n_missing": len(rest),
            "real_log_in_missing": sum(1 for i in rest if pipe.get(i, {}).get("logs_available")),
            "pipeline_mean_scored_vs_missing": {}}
    for j in JUDGES:
        a = [pipe[i][j] for i in llama_ids if pipe.get(i, {}).get(j) is not None]
        b = [pipe[i][j] for i in rest if pipe.get(i, {}).get(j) is not None]
        entry = {"scored": round(statistics.mean(a), 4) if a else None,
                 "missing": round(statistics.mean(b), 4) if b else None}
        if HAVE_SCIPY and a and b:
            from scipy.stats import mannwhitneyu
            entry["mannwhitney_p"] = round(float(mannwhitneyu(a, b).pvalue), 6)
        diag["pipeline_mean_scored_vs_missing"][j] = entry
    diag["parity_gpt_qwen_only_all_incidents"] = _wilcox(per_incident_zero(("gpt", "qwen")))
    diag["parity_per_judge_on_llama_subset"] = {
        j: _wilcox(per_incident_zero((j,), llama_ids)) for j in JUDGES}
    result["llama_zero_shot_subset"] = diag

    TABLE_FILE.write_text(json.dumps(result, indent=2))

    # readable summary
    lines = []
    lines.append("TABLE 7 (v3) — Conditions: zero-shot vs pipeline vs RAG")
    lines.append(f"Corpus: {result['corpus']}   |   {result['deterministic']}")
    lines.append("")
    lines.append(f"{'judge':<8}{'zero-shot':>12}{'pipeline':>12}{'RAG':>10}{'RAG-pipe':>12}")
    for j in JUDGES:
        pj = result["per_judge"][j]
        rd = per_judge_rag_delta[j]
        z = pj["zero_shot_mean"]; p = pj["pipeline_mean"]; r = pj["rag_mean"]
        lines.append(f"{j:<8}{(z if z is not None else '-'):>12}"
                     f"{(p if p is not None else '-'):>12}"
                     f"{(r if r is not None else '-'):>10}"
                     f"{(rd['mean_delta'] if rd['mean_delta'] is not None else '-'):>12}")
    lines.append("")
    dz = result["deltas"]["pooled_zero_minus_pipe"]
    dr = result["deltas"]["pooled_rag_minus_pipe"]
    lines.append("Pooled per incident (one delta per incident, mean over judges):")
    lines.append(f"  parity (zero - pipe): mean {dz['mean_delta']}  "
                 f"n={dz['n']} (nz={dz['n_nonzero']})  Wilcoxon p={dz['p']}")
    lines.append(f"  RAG    (rag  - pipe): mean {dr['mean_delta']}  "
                 f"n={dr['n']} (nz={dr['n_nonzero']})  Wilcoxon p={dr['p']}")
    lines.append("")
    lines.append("Per-judge parity (zero - pipe), paired n:")
    for j in JUDGES:
        pd = result["per_judge"][j]["parity_delta_zero_minus_pipe"]
        lines.append(f"  {j:<6} mean {pd['mean_delta']}  paired n={pd['n']} (nz={pd['n_nonzero']})  p={pd['p']}")
    ld = result["llama_zero_shot_subset"]
    lines.append("")
    lines.append(f"Llama zero-shot subset: scored {ld['n_scored']} ({ld['llama_zero_scored_ids']}), "
                 f"missing {ld['n_missing']} incl. {ld['real_log_in_missing']} real-log")
    for j, e in ld["pipeline_mean_scored_vs_missing"].items():
        lines.append(f"  pipeline under {j}: scored {e['scored']} vs missing {e['missing']} "
                     f"(MW p={e.get('mannwhitney_p')})")
    gq = ld["parity_gpt_qwen_only_all_incidents"]
    lines.append(f"  parity, GPT+Qwen only, all incidents: mean {gq['mean_delta']} n={gq['n']} p={gq['p']}")
    for j, e in ld["parity_per_judge_on_llama_subset"].items():
        lines.append(f"  parity on Llama subset, {j}: mean {e['mean_delta']} n={e['n']} p={e['p']}")
    lines.append("")
    lines.append("Per-judge RAG-pipe Wilcoxon:")
    for j in JUDGES:
        rd = per_judge_rag_delta[j]
        lines.append(f"  {j:<6} mean {rd['mean_delta']}  n={rd['n']} (nz={rd['n_nonzero']})  p={rd['p']}")
    lines.append("")
    lines.append("Zero-shot cross-judge matrix (row=judge, col=model scored):")
    lines.append(f"{'judge\\model':<12}" + "".join(f"{m:>10}" for m in MODELS))
    for j in JUDGES:
        row = result["zero_shot_cross"][j]
        lines.append(f"{j:<12}" + "".join(
            f"{(row[m]['mean'] if row[m]['mean'] is not None else '-'):>10}" for m in MODELS))
    txt = "\n".join(lines)
    SUMMARY_FILE.write_text(txt + "\n")
    log("\n" + txt)
    log(f"\nWrote {TABLE_FILE}")
    log(f"Wrote {SUMMARY_FILE}")
    log("PHASE 3 complete.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["gen", "judge", "agg"], default=None,
                    help="run a single phase (default: all three in order)")
    args = ap.parse_args()

    log(f"START conditions {datetime.now().isoformat()}")
    log(f"ollama_host = {rx.CONFIG['ollama_host']}")
    log(f"chromadb    = {os.environ.get('CHROMADB_PATH')}")
    log(f"scipy       = {HAVE_SCIPY}")

    incidents = rx.load_incidents()
    if os.environ.get("SMOKE_TEST"):
        n = int(os.environ["SMOKE_TEST"])
        incidents = incidents[:n]
        log(f"SMOKE_TEST: limited to {len(incidents)} incidents")
    narratives = {r["id"]: r.get("narrative", "") for r in read_jsonl(PRED_FILE).values()}
    log(f"pipeline narratives loaded: {len(narratives)}")
    missing = [i["id"] for i in incidents if i["id"] not in narratives]
    if missing:
        log(f"WARNING: {len(missing)} incidents missing cached narrative: {missing[:5]}")

    if args.only in (None, "gen"):
        run_generation(incidents, narratives)
    if args.only in (None, "judge"):
        gens = read_jsonl(GEN_FILE)
        run_judging(incidents, gens)
    if args.only in (None, "agg"):
        run_aggregate(incidents)
    log(f"DONE {datetime.now().isoformat()}")


if __name__ == "__main__":
    main()
