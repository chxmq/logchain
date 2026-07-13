#!/usr/bin/env python3
"""
Second-system generality check for the answer-leakage finding.

The positive control (research/experiments/positive_control) shows the LogChain
llama3.2:3b pipeline inflates 2.69x on the v1 answer-leaking logs vs the v2
symptom-only (gated) logs.  The obvious question: is that a property of one
small pipeline, or of the DATA?  This experiment answers it by running ZERO-SHOT
RCA with two much larger, architecturally different models --- GPT-4o-mini
(OpenAI) and Llama-3.3-70B (Groq) --- directly on the same 197 paired incidents'
leaky and gated logs, and judging every prediction with the SAME judge as the
positive control (gpt-4o-mini, temperature 0).  If the larger zero-shot models
ALSO score high on leaky and low on gated, the leak hands the answer to any
system, so the 2.69x finding generalizes across model scale and architecture.

Design (faithful reuse, no new prompts):
  - Incidents: the exact 197 ids in positive_control/data/checkpoint.jsonl,
    each with logs_leaky.txt (leaky) and logs.txt (gated).
  - Prediction: predict_root_cause() prompt copied verbatim from
    rag_real_world/run_experiment.py (temperature 0, max_tokens 200).
  - Judge: judge() prompt copied verbatim from positive_control/run_experiment.py
    (gpt-4o-mini, temperature 0, max_tokens 10) with fixed seed=42.
  - Metrics per system: mean leaky, mean gated, inflation ratio (leaky/gated)
    with a paired bootstrap 95% CI (seed 42), and n.

Operational safety (the user is paying and monitoring):
  - Keys are read from the repository-root .env only.
  - Checkpointed after EVERY incident (per-system JSONL) --- resumable, and the
    two systems run as independent processes so if one key dies the other
    continues.
  - On any auth / quota / 429 / insufficient_quota error, do ONE brief retry
    (and, for Groq, rotate through the provided keys); if it still fails, STOP
    that system's run immediately, save progress, and report
    "OPENAI KEY EXHAUSTED at N" / "GROQ KEY EXHAUSTED at N".  Never loop-retry a
    dead key, never fabricate scores.

Usage:
  python run_experiment.py --system openai    # gpt-4o-mini zero-shot
  python run_experiment.py --system groq      # llama-3.3-70b-versatile zero-shot
  python run_experiment.py --aggregate        # build results table from checkpoints
"""

import argparse
import json
import os
import random
import re
import statistics
import time
from pathlib import Path

from dotenv import dotenv_values

EXP_DIR = Path(__file__).resolve().parent
DATA = EXP_DIR / "data"
POS_CTRL = EXP_DIR.parent / "positive_control" / "data"
POS_CTRL_CKPT = POS_CTRL / "checkpoint.jsonl"
POS_CTRL_JSON = POS_CTRL / "positive_control.json"
INCIDENT_DIR = EXP_DIR.parents[1] / "data" / "real_incidents"
ENV_PATH = EXP_DIR.parents[2] / ".env"

SEED = 42
BOOT_N = 10_000
JUDGE_MODEL = "gpt-4o-mini"

# The two zero-shot "systems" (larger than the LogChain 3B pipeline).
SYSTEMS = {
    "gpt4o_mini": {"provider": "openai", "model": "gpt-4o-mini"},
    "llama70b": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
}
CLI_TO_SYS = {"openai": "gpt4o_mini", "groq": "llama70b"}

# LogChain positive-control reference (from positive_control/positive_control.json).
LOGCHAIN_REF = {"leaky": 0.604, "gated": 0.224, "ratio": 2.69, "n": 197}


class KeyExhausted(Exception):
    """Raised when a provider's key(s) are persistently unusable."""

    def __init__(self, provider):
        super().__init__(provider)
        self.provider = provider


def _classify(exc) -> str:
    """auth/quota/429/insufficient_quota -> 'exhaust'; everything else -> 'transient'."""
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    status = getattr(exc, "status_code", None)
    if status in (401, 403, 429):
        return "exhaust"
    if any(k in name for k in ("authentication", "permissiondenied", "ratelimit")):
        return "exhaust"
    markers = (
        "insufficient_quota", "invalid_api_key", "incorrect api key",
        "exceeded your current quota", "unauthorized", "rate limit",
        "too many requests", "status code: 401", "status code: 403",
        "status code: 429", "error code: 401", "error code: 403", "error code: 429",
    )
    if any(m in msg for m in markers):
        return "exhaust"
    return "transient"


class Provider:
    """OpenAI-compatible chat client with one brief retry, key rotation on
    exhaustion, and bounded retries on transient errors."""

    def __init__(self, name: str, keys):
        self.name = name  # 'openai' | 'groq'
        self.keys = keys
        self.idx = 0
        self._build()

    def _build(self):
        if self.name == "openai":
            from openai import OpenAI
            self.client = OpenAI(api_key=self.keys[self.idx])
        else:
            from groq import Groq
            self.client = Groq(api_key=self.keys[self.idx])

    def _rotate(self) -> bool:
        if self.idx + 1 < len(self.keys):
            self.idx += 1
            self._build()
            print(f"  [{self.name}] rotating to key index {self.idx}")
            return True
        return False

    def complete(self, model: str, prompt: str, max_tokens: int, seed=None):
        """Return response text, or None on persistent transient failure.
        Raise KeyExhausted when all keys are auth/quota/429-dead."""
        retried_current = False
        transient_tries = 0
        while True:
            try:
                kwargs = dict(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.0,
                    max_tokens=max_tokens,
                )
                if seed is not None:
                    kwargs["seed"] = seed
                r = self.client.chat.completions.create(**kwargs)
                return (r.choices[0].message.content or "").strip()
            except Exception as exc:
                kind = _classify(exc)
                if kind == "exhaust":
                    if not retried_current:
                        retried_current = True
                        print(f"  [{self.name}] auth/quota/429 ({type(exc).__name__}); one retry")
                        time.sleep(3)
                        continue
                    if self._rotate():
                        retried_current = False
                        time.sleep(1)
                        continue
                    raise KeyExhausted(self.name)
                transient_tries += 1
                if transient_tries >= 3:
                    print(f"  [{self.name}] transient failure x3 ({exc}); marking unscored")
                    return None
                time.sleep(2)


# --- Prompts copied verbatim from the referenced experiments ------------------

def predict_root_cause(provider: Provider, model: str, logs: str) -> str:
    """Zero-shot RCA prompt copied verbatim from
    rag_real_world/run_experiment.py :: JudgeClient.predict_root_cause (chat)."""
    prompt = (
        "Analyze these incident logs and identify the most likely root cause.\n\n"
        f"Logs:\n{logs}\n\n"
        "Respond with 1-3 sentences describing the root cause only:"
    )
    txt = provider.complete(model, prompt, max_tokens=200)
    return (txt or "").strip()


def judge(openai_prov: Provider, pred: str, gt: str):
    """Judge prompt copied verbatim from positive_control/run_experiment.py ::
    judge(); gpt-4o-mini, temperature 0, max_tokens 10, fixed seed."""
    if not pred or len(pred.strip()) < 5:
        return 0.0
    prompt = (
        f"Compare these two root cause descriptions and rate their similarity "
        f"from 0.0 to 1.0.\n\nGround Truth: {gt}\nPrediction: {pred}\n\n"
        f"Respond with ONLY a number between 0.0 and 1.0:"
    )
    txt = openai_prov.complete(JUDGE_MODEL, prompt, max_tokens=10, seed=SEED)
    if txt is None:
        return None
    try:
        return max(0.0, min(1.0, float(txt.strip())))
    except ValueError:
        m = re.search(r"(?<![\d.])(1(?:\.0+)?|0(?:\.\d+)?)(?!\d)", txt)
        return min(1.0, max(0.0, float(m.group(1)))) if m else None


# --- IO helpers ---------------------------------------------------------------

def load_ids():
    """The exact 197 paired incident ids from the positive control, in order."""
    ids, seen = [], set()
    for line in POS_CTRL_CKPT.read_text().splitlines():
        try:
            iid = json.loads(line)["id"]
        except (json.JSONDecodeError, KeyError):
            continue
        if iid not in seen:
            seen.add(iid)
            ids.append(iid)
    return ids


def load_done(ckpt: Path):
    done = {}
    if ckpt.exists():
        for line in ckpt.read_text().splitlines():
            try:
                rec = json.loads(line)
                done[rec["id"]] = rec
            except (json.JSONDecodeError, KeyError):
                continue
    return done


def _keys(cfg, name):
    return [k.strip() for k in cfg.get(name, "").split(",") if k.strip()]


# --- Per-system run -----------------------------------------------------------

def run_system(cli_system: str):
    sysname = CLI_TO_SYS[cli_system]
    spec = SYSTEMS[sysname]
    DATA.mkdir(parents=True, exist_ok=True)
    ids = load_ids()
    if os.environ.get("SMOKE_TEST"):
        n = int(os.environ.get("SMOKE_TEST", "2") or "2")
        ids = ids[:n]
        print(f"SMOKE_TEST: {len(ids)} incidents")

    cfg = dotenv_values(ENV_PATH)
    openai_keys = _keys(cfg, "OPENAI_API_KEY")
    if not openai_keys:
        raise SystemExit("OPENAI_API_KEY missing in .env (needed for the judge)")
    openai_prov = Provider("openai", openai_keys)  # judge for both systems

    if spec["provider"] == "groq":
        groq_keys = _keys(cfg, "GROQ_API_KEY")
        if not groq_keys:
            raise SystemExit("GROQ_API_KEY missing in .env")
        pred_prov = Provider("groq", groq_keys)
    else:
        pred_prov = openai_prov

    ckpt = DATA / f"checkpoint_{sysname}.jsonl"
    done = load_done(ckpt)
    print(f"System '{sysname}' ({spec['provider']}:{spec['model']}) "
          f"over {len(ids)} incidents; {len(done)} already done")

    exhausted = None
    for i, iid in enumerate(ids, 1):
        if iid in done:
            continue
        d = INCIDENT_DIR / iid
        gt = json.loads((d / "ground_truth.json").read_text())["root_cause"]
        leaky_logs = (d / "logs_leaky.txt").read_text()
        gated_logs = (d / "logs.txt").read_text()
        try:
            leaky_pred = predict_root_cause(pred_prov, spec["model"], leaky_logs)
            leaky_score = judge(openai_prov, leaky_pred, gt) if leaky_pred else None
            gated_pred = predict_root_cause(pred_prov, spec["model"], gated_logs)
            gated_score = judge(openai_prov, gated_pred, gt) if gated_pred else None
        except KeyExhausted as ke:
            exhausted = (ke.provider, i)
            break

        rec = {
            "id": iid, "system": sysname,
            "leaky_score": leaky_score, "gated_score": gated_score,
            "leaky_pred": (leaky_pred or "")[:240],
            "gated_pred": (gated_pred or "")[:240],
        }
        with open(ckpt, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        done[iid] = rec
        fmt = lambda v: "None" if v is None else f"{v:.2f}"
        print(f"[{i}/{len(ids)}] {iid}: leaky={fmt(leaky_score)} gated={fmt(gated_score)}")

    status = {
        "system": sysname,
        "pred_provider": spec["provider"],
        "pred_model": spec["model"],
        "completed": len(done),
        "total": len(ids),
        "key_status": "held",
    }
    if exhausted:
        prov, at = exhausted
        status["key_status"] = f"{prov.upper()} EXHAUSTED at {at}"
        status["exhausted_provider"] = prov.upper()
        status["exhausted_at"] = at
        print(f"\n{prov.upper()} KEY EXHAUSTED at {at} "
              f"(system '{sysname}', {len(done)}/{len(ids)} incidents saved)")
    else:
        print(f"\nSystem '{sysname}' complete: {len(done)}/{len(ids)} incidents, key held")
    (DATA / f"status_{sysname}.json").write_text(json.dumps(status, indent=2))


# --- Aggregation --------------------------------------------------------------

def _bootstrap_ci(paired):
    rng = random.Random(SEED)
    ratios = []
    for _ in range(BOOT_N):
        sample = [rng.choice(paired) for _ in paired]
        lm = statistics.mean(a for a, _ in sample)
        gm = statistics.mean(b for _, b in sample)
        ratios.append(lm / max(gm, 1e-9))
    ratios.sort()
    return [round(ratios[int(0.025 * BOOT_N)], 3), round(ratios[int(0.975 * BOOT_N)], 3)]


def aggregate():
    DATA.mkdir(parents=True, exist_ok=True)
    combined = []
    rows = []
    for sysname, spec in SYSTEMS.items():
        done = load_done(DATA / f"checkpoint_{sysname}.jsonl")
        combined.extend(done.values())
        paired = [
            (r["leaky_score"], r["gated_score"])
            for r in done.values()
            if r.get("leaky_score") is not None and r.get("gated_score") is not None
        ]
        if not paired:
            print(f"System '{sysname}': no scored pairs yet, skipping")
            continue
        lm = statistics.mean(a for a, _ in paired)
        gm = statistics.mean(b for _, b in paired)
        rows.append({
            "system": sysname,
            "model": spec["model"],
            "leaky_mean": round(lm, 4),
            "gated_mean": round(gm, 4),
            "inflation_ratio": round(lm / max(gm, 1e-9), 3),
            "inflation_ratio_ci95": _bootstrap_ci(paired),
            "n": len(paired),
        })

    # Merged single-writer checkpoint view (named artifact).
    with open(DATA / "checkpoint.jsonl", "w") as fh:
        for rec in combined:
            fh.write(json.dumps(rec) + "\n")

    report = {
        "judge": JUDGE_MODEL,
        "seed": SEED,
        "boot_n": BOOT_N,
        "logchain_reference": LOGCHAIN_REF,
        "systems": rows,
    }
    (DATA / "results.json").write_text(json.dumps(report, indent=2))

    print("\n" + "=" * 78)
    print("SECOND-SYSTEM GENERALITY: zero-shot RCA on leaky vs gated logs")
    print("=" * 78)
    hdr = f"{'system':<26}{'leaky':>8}{'gated':>8}{'ratio':>8}  {'95% CI':>16}{'n':>6}"
    print(hdr)
    print("-" * 78)
    print(f"{'LogChain llama3.2:3b*':<26}{LOGCHAIN_REF['leaky']:>8.3f}"
          f"{LOGCHAIN_REF['gated']:>8.3f}{LOGCHAIN_REF['ratio']:>8.2f}"
          f"  {'[2.449, 2.957]':>16}{LOGCHAIN_REF['n']:>6}")
    for r in rows:
        ci = f"[{r['inflation_ratio_ci95'][0]}, {r['inflation_ratio_ci95'][1]}]"
        print(f"{r['model']:<26}{r['leaky_mean']:>8.3f}{r['gated_mean']:>8.3f}"
              f"{r['inflation_ratio']:>8.2f}  {ci:>16}{r['n']:>6}")
    print("-" * 78)
    print("* LogChain row is the positive-control reference (pipeline, not zero-shot).")
    print(json.dumps(report, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", choices=["openai", "groq"])
    ap.add_argument("--aggregate", action="store_true")
    args = ap.parse_args()
    if args.aggregate:
        aggregate()
    elif args.system:
        run_system(args.system)
    else:
        ap.error("pass --system {openai,groq} or --aggregate")


if __name__ == "__main__":
    main()
