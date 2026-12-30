#!/usr/bin/env python3
"""
Conditions experiment: zero-shot vs pipeline vs pipeline+RAG on the gated benchmark.

Corpus: 50 real + 200 synthetic = 250 incidents, every one with a gated
or a real logs.txt.  Three conditions:

  zero-shot : each judge's OWN model does RCA directly on the raw logs
              (claude-haiku-5-5, llama3.3:70b, qwen3:32b).  Each zero-shot
              prediction is then cross-judged by ALL 3 judges.
  pipeline  : the deterministic LogChain narrative (llama3.2:3b).  REUSED from
              results/accuracy (predictions + judged); never regenerated or
              re-judged here.
  rag       : the pipeline narrative re-articulated with a leave-one-out
              retrieved neighbour (top-1 over the other 249 postmortems,
              self-excluded by id).  Written by tools/write_narratives.py
              --set rag (rag.jsonl) and cross-judged here by all 3 judges.

Everything deterministic: temperature 0 everywhere, seed 42 on all ollama
generation/judging (the Claude judge uses no sampling parameters, matching
run_experiment.py).  The Llama judge is the open weights on the Ollama server
LLAMA_HOST names.

Reuses the machinery in run_experiment.py (JudgeClient, load_incidents, prompts).
Reads and writes results/baselines, or the same folder under RESULTS_DIR.

Resumability
------------
Phases, each independently resumable (--only; --judge limits JUDGE to one judge):
  0) CARRY -> start a new results folder from the committed one: the Qwen
              zero-shot answers, which are not regenerated (every cell is
              judged afresh).  Optional; without it every
              answer is generated and every cell judged afresh.
  1) GEN   -> generations.jsonl   (zero-shot x3 + rag text per incident).
              Only what is missing is generated.  An answer that did not arrive
              is not stored; the next run asks again.
  2) JUDGE -> judged_<judge>.jsonl (per-judge, checkpoint every incident; each
              row stores the model name the judge's responses returned)
  3) AGG   -> conditions.json + conditions_summary.txt

Key-exhaustion rule: checkpoint after EVERY incident.
If the Claude API returns quota/auth/429/insufficient_quota that survives one
brief retry, STOP that arm, save progress, print
"CLAUDE KEY EXHAUSTED at N", and move on.  No loop-retry, no fabrication.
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
PROJECT = HERE.parents[1]                       # research/
RESULTS = Path(os.environ.get("RESULTS_DIR", PROJECT / "results"))
JUDGED_PIPE = RESULTS / "accuracy" / "judgments.jsonl"     # pipeline judge scores (reuse)

OUT_DIR = Path(os.environ.get("CONDITIONS_OUT", str(RESULTS / "baselines")))
OUT_DIR.mkdir(parents=True, exist_ok=True)
GEN_FILE = OUT_DIR / "generations.jsonl"
RAG_FILE = OUT_DIR / "rag.jsonl"                # tools/write_narratives.py --set rag
COMMITTED = PROJECT / "results" / "baselines"
CARRIED = ("zero_qwen",)             # texts that are not regenerated; CARRY keeps them and their scores
MAX_CONSECUTIVE_FAILURES = 5
TABLE_FILE = OUT_DIR / "conditions.json"
SUMMARY_FILE = OUT_DIR / "conditions_summary.txt"

JUDGES = ["claude", "llama", "qwen"]                # cross-judge everything
MODELS = ["claude", "llama", "qwen"]                # zero-shot generators
# pacing (seconds) to stay under provider rate limits during a long run
PACE = {"claude": 0.0, "llama": 0.0, "qwen": 0.0}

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
                r = judge.client.generate(model=model, prompt=prompt, options=rx.answer_options(judge.judge_config))
                t = re.sub(r"<think>.*?</think>", "", r.response, flags=re.DOTALL).strip()
                return t, "ok"
            if jt == "anthropic":
                r = judge.client.messages.create(
                    model=model, max_tokens=200, thinking={"type": "disabled"}, output_config={"effort": "low"},
                    messages=[{"role": "user", "content": prompt}],
                )
                return "".join(b.text for b in r.content if b.type == "text").strip(), "ok"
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


def run_carry():
    """Start OUT_DIR from the committed results: the answers that are not regenerated and the
    scores their judges gave them.  Each carried row says which cells it carries."""
    if OUT_DIR.resolve() == COMMITTED.resolve():
        raise SystemExit("CARRY copies from the committed results into another folder: set RESULTS_DIR")
    for name in ("generations.jsonl",):
        if (OUT_DIR / name).exists():
            log(f"  {name} exists in {OUT_DIR}: left as it is")
            continue
        texts = read_jsonl(COMMITTED / "generations.jsonl")
        rows = []
        for iid, r in read_jsonl(COMMITTED / name).items():
            # a score is carried only with the text it scored
            cells = {f: r[f] for f in CARRIED if r.get(f) not in (None, "") and (texts[iid].get(f) or "").strip()}
            rows.append({"id": iid, **cells, "carried": sorted(cells)})
        (OUT_DIR / name).write_text("".join(json.dumps(r) + "\n" for r in rows))
        log(f"  {name}: {len(rows)} rows, {sum(len(r['carried']) for r in rows)} cells carried")
    log("CARRY complete.")


def run_generation(incidents):
    log("=" * 70)
    log("PHASE 1: GENERATION (zero-shot x3; rag from rag.jsonl)")
    log("=" * 70)

    rag = read_jsonl(RAG_FILE)
    done = read_jsonl(GEN_FILE)
    wanted = {m for m in MODELS if any(not (done.get(inc["id"], {}).get(f"zero_{m}") or "").strip() for inc in incidents)}
    gens = {}
    gen_stopped = set()
    for m in sorted(wanted):
        try:
            gens[m] = rx.JudgeClient(m)
        except Exception as e:
            log(f"  generator {m} unavailable: {e}")
            gen_stopped.add(m)
    log(f"  {len(done)}/{len(incidents)} rows stored; answers still to generate from: {sorted(wanted) or 'none'}; "
        f"rag texts available: {len(rag)}")

    streak = {m: 0 for m in MODELS}
    with open(GEN_FILE, "a") as fh:
        for i, inc in enumerate(incidents):
            iid = inc["id"]
            rec = dict(done.get(iid) or {"id": iid})
            stored = dict(rec)

            # zero-shot from each model whose answer is not stored yet
            for m in MODELS:
                if (rec.get(f"zero_{m}") or "").strip() or m in gen_stopped or m not in gens:
                    continue
                txt, st = gen_zero(gens[m], inc["logs"])
                if txt:
                    rec[f"zero_{m}"] = txt
                # An answer that did not arrive is not stored: the next run asks again.
                streak[m] = 0 if txt else streak[m] + 1
                if st == "exhausted":
                    log(f"  {m.upper()} KEY EXHAUSTED at {i+1} (zero-shot generation)")
                    gen_stopped.add(m)
                elif streak[m] >= MAX_CONSECUTIVE_FAILURES:
                    log(f"  {m}: {streak[m]} answers in a row did not arrive; stopping this model. Is its endpoint up?")
                    gen_stopped.add(m)
                if PACE.get(m):
                    time.sleep(PACE[m])

            # RAG: the re-articulation and its neighbour, as write_narratives.py stored them
            if iid in rag and rec.get("rag_pred") != rag[iid]["rag_pred"]:
                rec.update({k: rag[iid][k] for k in ("rag_pred", "retrieval_distance", "neighbor_id")})

            if rec != stored:
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
            if (i + 1) % 10 == 0 or i < 3:
                log(f"  [{i+1}/{len(incidents)}] {iid} "
                    + " ".join(f"{k}={len(rec.get(k) or '')}" for k in ("zero_claude", "zero_llama", "zero_qwen", "rag_pred")))

    final = read_jsonl(GEN_FILE)
    lacking = {k: sum(not (final.get(inc["id"], {}).get(k) or "").strip() for inc in incidents)
               for k in ("zero_claude", "zero_llama", "zero_qwen", "rag_pred")}
    log(f"PHASE 1 complete. Texts still missing: {lacking}")
    return sum(lacking.values())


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


def _scored(rec, g):
    """Every prediction that can be scored has a score.  A None left by a judge
    error or key exhaustion is retried; an empty prediction stays None."""
    if rec is None:
        return False
    preds = {"rag": g.get("rag_pred", ""), **{"zero_" + m: g.get("zero_" + m, "") for m in MODELS}}
    return all(rec.get(f) is not None for f, p in preds.items() if p and len(p.strip()) >= 5)


def run_judging(incidents, gens, judges=JUDGES):
    log("=" * 70)
    log("PHASE 2: JUDGING (cross-judge zero-shot x3 + rag)")
    log("=" * 70)
    gt = {inc["id"]: inc["root_cause"] for inc in incidents}

    for jname in judges:
        out = OUT_DIR / f"judged_{jname}.jsonl"
        done = read_jsonl(out)
        if all(_scored(done.get(inc["id"]), gens[inc["id"]]) for inc in incidents if inc["id"] in gens):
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
                g = gens.get(iid)
                if not g or _scored(done.get(iid), g):
                    continue
                g_gt = gt[iid]
                # Keep earlier scores; read_jsonl takes the last row per id.
                rec = dict(done.get(iid) or {"id": iid})
                # diagonal first (this judge scoring its own model), then rag,
                # then the two off-diagonal zero-shots -> maximise captured
                # data if exhaustion hits mid-incident.
                order = [("zero_" + jname, g.get("zero_" + jname, ""))]
                order.append(("rag", g.get("rag_pred", "")))
                for m in MODELS:
                    if m != jname:
                        order.append(("zero_" + m, g.get("zero_" + m, "")))
                for field, pred in order:
                    if rec.get(field) is not None:
                        continue
                    if stopped:
                        rec[field] = None
                        continue
                    judge.last_model = None
                    s, st = score_one(judge, pred, g_gt)
                    rec[field] = s
                    if judge.last_model:       # the model name the response returned
                        rec["judge_model"] = "|".join(sorted({*filter(None, (rec.get("judge_model") or "").split("|")),
                                                              str(judge.last_model)}))
                    if st == "exhausted":
                        log(f"  {jname.upper()} KEY EXHAUSTED at {i+1} (judging). Saving + stopping arm.")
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
# AGGREGATION -> condition means + deltas + Wilcoxon
# ---------------------------------------------------------------------------
def _wilcox(deltas):
    d = [round(x, 6) for x in deltas if x is not None]      # rounded, so that equal differences tie in the test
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
    pipe = read_jsonl(JUDGED_PIPE)                 # {id: {claude,llama,qwen}}
    judged = {j: read_jsonl(OUT_DIR / f"judged_{j}.jsonl") for j in JUDGES}
    gens = read_jsonl(GEN_FILE)
    ids = [inc["id"] for inc in incidents]

    # A generation that never happened is UNSCORED, not wrong: some judged rows
    # carry a 0.0 for an empty prediction, so gate every score on its generation existing.
    gen_key = {"rag": "rag_pred", **{"zero_" + m: "zero_" + m for m in MODELS}}
    for j in JUDGES:
        for i, row in judged[j].items():
            for cell, gk in gen_key.items():
                if not (gens.get(i, {}).get(gk) or "").strip():
                    row[cell] = None

    result = {
        "generated": datetime.now().isoformat(),
        "n_incidents": len(ids),
        "corpus": "50 real + 200 synthetic = 250 (real logs and gated logs)",
        "deterministic": "temp 0 everywhere; seed 42 on ollama gen/judge",
        "pipeline_source": "research/results/accuracy/judgments.jsonl",
        "note_zero_shot": "per-judge zero-shot mean = judge scoring its OWN "
                          "model's prediction (diagonal). Full 3x3 cross-judge "
                          "matrix in 'zero_shot_cross'.",
        "note_rag_chain": "RAG re-articulation grounded on the raw logs as "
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

    TABLE_FILE.write_text(json.dumps(result, indent=2))

    # readable summary
    lines = []
    lines.append("Conditions: zero-shot vs pipeline vs RAG")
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
    lines.append("Per-judge RAG-pipe Wilcoxon:")
    for j in JUDGES:
        rd = per_judge_rag_delta[j]
        lines.append(f"  {j:<6} mean {rd['mean_delta']}  n={rd['n']} (nz={rd['n_nonzero']})  p={rd['p']}")
    lines.append("")
    lines.append("Zero-shot cross-judge matrix (row=judge, col=model scored):")
    header = "judge\\model"     # outside the f-string: a backslash inside one is a SyntaxError before 3.12
    lines.append(f"{header:<12}" + "".join(f"{m:>10}" for m in MODELS))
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
    ap.add_argument("--only", choices=["carry", "gen", "judge", "agg"], default=None,
                    help="run a single phase (default: gen, judge, agg in order)")
    ap.add_argument("--judge", choices=JUDGES, help="judge phase: this judge only (llama: Llama 3.3 70B, open weights)")
    args = ap.parse_args()

    log(f"START conditions {datetime.now().isoformat()}")
    log(f"ollama_host = {rx.CONFIG['ollama_host']}")
    log(f"results     = {OUT_DIR}")
    log(f"scipy       = {HAVE_SCIPY}")

    incidents = rx.load_incidents()
    if os.environ.get("SMOKE_TEST"):
        n = int(os.environ["SMOKE_TEST"])
        incidents = incidents[:n]
        log(f"SMOKE_TEST: limited to {len(incidents)} incidents")

    if args.only == "carry":
        run_carry()
    if args.only in (None, "gen"):
        missing = run_generation(incidents)
        if missing and args.only == "gen":
            sys.exit(f"{missing} texts are still missing: run the gen phase again")
    if args.only in (None, "judge"):
        gens = read_jsonl(GEN_FILE)
        run_judging(incidents, gens, [args.judge] if args.judge else JUDGES)
    if args.only in (None, "agg"):
        run_aggregate(incidents)
    log(f"DONE {datetime.now().isoformat()}")


if __name__ == "__main__":
    main()
