#!/usr/bin/env python3
"""
Zero-shot readers for the answer-leakage finding.

The positive control (research/experiments/positive_control) shows the LogChain
llama3.2:3b pipeline scoring several times higher on the leaky (answer-conditioned)
logs than on the gated (symptom-only) logs.  The obvious question: is that a
property of one small pipeline, or of the DATA?  This experiment answers it by
running ZERO-SHOT RCA with two much larger, architecturally different models ---
Claude (claude-haiku-5-5, Anthropic API) and Llama-3.3-70B (open weights, Ollama) ---
directly on the same 200 paired incidents' leaky and gated logs.  If the larger
zero-shot models ALSO score high on leaky and low on gated, the leak hands the
answer to any system, so the finding generalizes across model scale and architecture.

Design (faithful reuse, no new prompts):
  - Incidents: every incident with logs_leaky.txt (leaky) and logs.txt (gated):
    the 200 synthetic ones.
  - Prediction: predict_root_cause() prompt copied verbatim from
    baselines/run_experiment.py (max_tokens 200).
  - This script stores the answers in full.  They are judged, with the pipeline
    narratives and the line extractors, in one session per judge by
    tools/judge_tables.py --table positive_control, and aggregated by
    positive_control/analyze_inflation.py.

Operational safety:
  - The Anthropic key is read from the repository-root .env only.  The Llama
    answers come from the Ollama server LLAMA_HOST (or OLLAMA_HOST) names, the
    client path of positive_control/run_multi_judge.py, with a 200-token limit.
  - An answer is stored in full.  An incident whose answer did not arrive is
    not stored and is run again by the next invocation.
  - Checkpointed after EVERY incident (per-system JSONL), resumable, and the
    two systems run as independent processes so if one key dies the other
    continues.
  - On any auth / quota / 429 / insufficient_quota error, do ONE brief retry
    (and rotate through the provided keys); if it still fails, STOP
    that system's run immediately, save progress, and report
    "ANTHROPIC KEY EXHAUSTED at N".  Never loop-retry a dead key.

Usage:
  python run_experiment.py --system claude    # claude-haiku-5-5 zero-shot
  python run_experiment.py --system llama     # llama3.3:70b zero-shot
"""

import argparse
import json
import os
import time
from pathlib import Path

from dotenv import dotenv_values

EXP_DIR = Path(__file__).resolve().parent
DATA = Path(os.environ["RESULTS_DIR"]) / "larger_readers" if os.environ.get("RESULTS_DIR") else EXP_DIR / "data"
INCIDENT_DIR = EXP_DIR.parents[1] / "data" / "real_incidents"
ENV_PATH = EXP_DIR.parents[2] / ".env"

SEED = 42
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")   # the Claude reader; CLAUDE_MODEL overrides
MAX_CONSECUTIVE_FAILURES = 5

# The two zero-shot "systems" (larger than the LogChain 3B pipeline).
SYSTEMS = {
    "claude": {"provider": "anthropic", "model": CLAUDE_MODEL},
    "llama70b": {"provider": "ollama", "model": "llama3.3:70b"},
}
CLI_TO_SYS = {"claude": "claude", "llama": "llama70b"}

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
    """Anthropic / Ollama client with one brief retry, key rotation on
    exhaustion, and bounded retries on transient errors."""

    def __init__(self, name: str, keys):
        self.name = name  # 'anthropic' | 'ollama'
        self.keys = keys
        self.idx = 0
        self.last_model = None   # the model name the last response returned
        self._build()

    def _build(self):
        if self.name == "anthropic":
            import anthropic
            self.client = anthropic.Anthropic(api_key=self.keys[self.idx])
        else:
            import ollama
            host = os.environ.get("LLAMA_HOST") or os.environ.get("OLLAMA_HOST")
            if not host:
                raise SystemExit("set LLAMA_HOST (or OLLAMA_HOST) to the Ollama endpoint serving llama3.3:70b")
            headers = None      # proxy-auth headers of a remote endpoint, as the other scripts send them
            if os.environ.get("MODAL_KEY") and os.environ.get("MODAL_SECRET"):
                headers = {"Modal-Key": os.environ["MODAL_KEY"], "Modal-Secret": os.environ["MODAL_SECRET"]}
            self.client = ollama.Client(host=host, timeout=900, headers=headers)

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
                if self.name == "ollama":
                    r = self.client.generate(model=model, prompt=prompt, options={
                        "temperature": 0.0, "seed": SEED, "num_predict": max_tokens})
                    self.last_model = r.model
                    return (r.response or "").strip()
                # Thinking off and low effort: a short plain answer.  Sampling parameters and a seed are
                # not sent: the model rejects non-default sampling values and has no seed.
                r = self.client.messages.create(
                    model=model, max_tokens=max(max_tokens, 16),
                    thinking={"type": "disabled"}, output_config={"effort": "low"},
                    messages=[{"role": "user", "content": prompt}],
                )
                self.last_model = getattr(r, "model", None)
                return "".join(b.text for b in r.content if b.type == "text").strip()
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
    baselines/run_experiment.py :: JudgeClient.predict_root_cause (chat)."""
    prompt = (
        "Analyze these incident logs and identify the most likely root cause.\n\n"
        f"Logs:\n{logs}\n\n"
        "Respond with 1-3 sentences describing the root cause only:"
    )
    txt = provider.complete(model, prompt, max_tokens=200)
    return (txt or "").strip()


# --- IO helpers ---------------------------------------------------------------

def load_ids():
    """Every incident with a leaky and a gated log: the 200 pairs of the positive control."""
    return sorted(d.name for d in INCIDENT_DIR.glob("incident_*") if (d / "logs_leaky.txt").exists())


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

    ckpt = DATA / f"checkpoint_{sysname}.jsonl"
    done = load_done(ckpt)
    print(f"System '{sysname}' ({spec['provider']}:{spec['model']}) "
          f"over {len(ids)} incidents; {len(done)} already done")
    if all(i in done for i in ids):
        return

    cfg = {**dotenv_values(ENV_PATH), **os.environ}
    if spec["provider"] == "anthropic":
        claude_keys = _keys(cfg, "ANTHROPIC_API_KEY")
        if not claude_keys:
            raise SystemExit("ANTHROPIC_API_KEY is neither in the environment nor in .env")
        pred_prov = Provider("anthropic", claude_keys)
    else:
        pred_prov = Provider("ollama", [None])

    exhausted = None
    streak = 0
    for i, iid in enumerate(ids, 1):
        if iid in done:
            continue
        d = INCIDENT_DIR / iid
        leaky_logs = (d / "logs_leaky.txt").read_text()
        gated_logs = (d / "logs.txt").read_text()
        try:
            leaky_pred = predict_root_cause(pred_prov, spec["model"], leaky_logs)
            gated_pred = predict_root_cause(pred_prov, spec["model"], gated_logs)
            pred_model = pred_prov.last_model
            if not leaky_pred or not gated_pred:
                # The call failed or returned nothing: not an answer.  Retried by the next run.
                streak += 1
                print(f"[{i}/{len(ids)}] {iid}: no answer, not stored; run again to retry")
                if streak >= MAX_CONSECUTIVE_FAILURES:
                    raise SystemExit(f"{streak} incidents in a row without an answer: is the model endpoint up?")
                continue
            streak = 0
        except KeyExhausted as ke:
            exhausted = (ke.provider, i)
            break

        rec = {
            "id": iid, "system": sysname,
            "leaky_pred": leaky_pred, "gated_pred": gated_pred,
            "pred_model": pred_model,
        }
        with open(ckpt, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        done[iid] = rec
        print(f"[{i}/{len(ids)}] {iid}: stored")

    if exhausted:
        prov, at = exhausted
        print(f"\n{prov.upper()} KEY EXHAUSTED at {at} "
              f"(system '{sysname}', {len(done)}/{len(ids)} incidents saved)")
    else:
        print(f"\nSystem '{sysname}' complete: {len(done)}/{len(ids)} incidents, key held")
    missing = sum(iid not in done for iid in ids)
    if missing:
        raise SystemExit(f"{missing} incidents have no stored answer yet: run the same command again")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", choices=list(CLI_TO_SYS), required=True,
                    help="llama: Llama 3.3 70B, open weights, from LLAMA_HOST")
    run_system(ap.parse_args().system)


if __name__ == "__main__":
    main()
