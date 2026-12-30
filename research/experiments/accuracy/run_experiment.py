#!/usr/bin/env python3
"""
RCA accuracy of the LogChain pipeline under three LLM judges.
Runs the production pipeline (LogParser, GraphGenerator, summary prompt) on
every incident's logs and scores its narrative against the documented cause.
"""

import os
import sys
import json
import time
import random
import re
import argparse
import statistics
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional

# --- Backend Integration ---
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app" / "backend"))
try:
    from app.models import LogEntry, LogChain
    from app.graph_generator import GraphGenerator
    from app.log_parser import LogParser
    from app.context_builder import ContextBuilder
    from app.prompts import summary_prompt
    from app.config import OLLAMA_HEADERS   # proxy-auth headers of a remote endpoint (MODAL_KEY, MODAL_SECRET), else empty
except ImportError as e:
    print(f"Error importing backend modules: {e}")
    sys.exit(1)
# ---------------------------

if 'SSL_CERT_FILE' in os.environ:
    del os.environ['SSL_CERT_FILE']

import httpx
import ollama

CONFIG = {
    "ollama_host": os.environ.get("OLLAMA_HOST", "http://localhost:11435"),
    "model": "llama3.2:3b",
    "temperature": 0.0,
    "runs_per_incident": 3,
    "train_ratio": 0.75,
    "random_seed": 42,
    # Seconds a parser call may take.  A longer limit cannot change an answer, only let a slow one arrive.
    "parse_timeout": float(os.environ.get("PARSE_TIMEOUT", 180)),
    "judges": {
        # An Ollama judge is served from the host its host_env variable names, else from OLLAMA_HOST.
        "qwen": {"model": "qwen3:32b", "type": "ollama", "host_env": "QWEN_HOST"},
        # Claude Haiku 5.5, Anthropic API (ANTHROPIC_API_KEY); CLAUDE_MODEL overrides the model id.
        "claude": {"model": os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5"), "type": "anthropic"},
        # Llama 3.3 70B, open weights.  "llama" is its key in the result files and fields.
        "llama": {"model": "llama3.3:70b", "type": "ollama", "host_env": "LLAMA_HOST"},
    }
}

PROJECT_ROOT = Path(__file__).parent.parent.parent
INCIDENT_DIR = PROJECT_ROOT / "data" / "real_incidents"


class JudgeClient:
    """Unified interface for different LLM judges."""
    
    def __init__(self, judge_name: str):
        self.judge_name = judge_name
        self.judge_config = CONFIG["judges"][judge_name]
        self.client = None
        self.last_model = self.last_fingerprint = None
        self._init_client()
    
    def _init_client(self):
        judge_type = self.judge_config["type"]
        
        if judge_type == "ollama":
            host = os.environ.get(self.judge_config.get("host_env", "")) or CONFIG["ollama_host"]
            self.client = ollama.Client(host=host, timeout=900, headers=OLLAMA_HEADERS or None)

        elif judge_type == "anthropic":
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise ValueError("ANTHROPIC_API_KEY is not set. Without a valid key, judge scores would be fabricated. Aborting.")
            import anthropic
            self.client = anthropic.Anthropic()

    def score(self, prediction: str, ground_truth: str) -> float:
        """Score prediction against ground truth."""
        if not prediction or len(prediction.strip()) < 5:
            return 0.0
        
        prompt = f"""Compare these two root cause descriptions and rate their similarity from 0.0 to 1.0.

Ground Truth: {ground_truth}
Prediction: {prediction}

Respond with ONLY a number between 0.0 and 1.0:"""

        for attempt in range(3):
            try:
                score = self._call_judge(prompt)
                if score is not None:
                    return score
            except Exception as e:
                print(f"  Judge attempt {attempt+1}/3 failed: {e}")
                time.sleep(2)
        
        # All retries exhausted — return None so the caller can EXCLUDE this
        # incident from accuracy instead of silently counting it as wrong.
        print(f"  ⚠ WARNING: all scoring attempts failed for judge '{self.judge_name}'. "
              f"Marking unscored. Check API key and connectivity.")
        return None
    
    def _call_judge(self, prompt: str) -> Optional[float]:
        model = self.judge_config["model"]
        if self.judge_config["type"] == "ollama":
            response = self.client.generate(
                model=model,
                prompt=prompt,
                options={"temperature": 0.0, "seed": CONFIG["random_seed"]}
            )
            text = response.response.strip()
            # Strip <think>...</think> blocks from qwen3 responses
            text = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()
        else:
            # Thinking off and low effort: a plain number, as the other judges give.  Sampling
            # parameters are not sent: the model rejects non-default values.
            response = self.client.messages.create(
                model=model, max_tokens=16, thinking={"type": "disabled"},
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": prompt}],
            )
            text = "".join(b.text for b in response.content if b.type == "text").strip()

        # The model that answered, as the response names it: stored with every judged row.
        self.last_model = getattr(response, "model", None)
        self.last_fingerprint = getattr(response, "system_fingerprint", None)
        match = re.search(r'(?<![\d.])(1(?:\.0+)?|0(?:\.\d+)?)(?!\d)', text)
        if match:
            return min(1.0, max(0.0, float(match.group(1))))
        return None


def load_incidents() -> List[Dict]:
    """Load all real-world incidents."""
    incidents = []
    
    for folder in sorted(INCIDENT_DIR.glob("incident_*")):
        try:
            with open(folder / "ground_truth.json") as f:
                gt = json.load(f)
            with open(folder / "postmortem.md") as f:
                postmortem = f.read()
            logs_file = folder / "logs.txt"
            logs = logs_file.read_text() if logs_file.exists() else ""
            
            incidents.append({
                "id": folder.name,
                "root_cause": gt.get("root_cause", ""),
                "category": gt.get("category", "Unknown"),
                "postmortem": postmortem,
                "logs": logs
            })
        except Exception as e:
            print(f"  WARNING: skipping malformed incident dir {folder.name}: {e}")
    return incidents


def run_logchain(logs: str) -> dict:
    """Run the full LogChain pipeline and return BOTH of its outputs:

    - "line": the deterministic heuristic root cause (a verbatim log line) —
      what the UI shows as the stable identifier;
    - "narrative": the LLM-articulated root-cause explanation generated from
      the causal chain (the system's root_cause_expln) — the system's actual
      causal claim, and the fair object of comparison against a narrative
      ground truth.

    A run the model endpoint broke (unreachable, timed out, error status)
    carries ``"failed": True``: callers exclude it from scoring and never
    cache it, so an infrastructure blip is retried instead of being scored
    0.0 forever.  Any other error is this system's own answer for the
    incident (an unparseable narrative, a crash on this input) and is scored
    like an empty answer: excluding it would fail the same way on every
    retry and lift the mean.
    """
    try:
        if not logs or len(logs) < 10:
            return {"line": "Insufficient logs", "narrative": "Insufficient logs"}

        # 1. Parse using actual LLM-based LogParser
        parser = LogParser(model=CONFIG["model"], timeout=CONFIG["parse_timeout"])
        log_chain = parser.parse_log(logs)
        parse_stats = {
            "parsed_lines": log_chain.parsed_lines,
            "total_lines": log_chain.total_lines,
            "parse_errors": len(log_chain.parse_errors),
        }

        # 2. Build DAG and find heuristic root cause
        generator = GraphGenerator(log_chain)
        dag = generator.generate_dag()

        # 3. Articulate the causal narrative from the chain (same prompt and
        #    model as the production summary stage).
        context = ContextBuilder(dag).build_context()
        client = ollama.Client(host=CONFIG["ollama_host"], timeout=120)
        resp = client.generate(
            model=CONFIG["model"],
            prompt=summary_prompt("\n".join(context.causal_chain)),
            format="json",
            options={"temperature": CONFIG["temperature"], "seed": CONFIG["random_seed"], "num_ctx": 8192},
        )
        narrative = ""
        try:
            narrative = str(json.loads(resp.response).get("root_cause", "") or "")
        except (ValueError, AttributeError, TypeError) as e:
            print(f"  narrative unusable, scored as empty: {e}")

        # The error text, not only its count: it says when a parser call failed and the
        # deterministic handlers answered in the model's place (parse_call_failures).
        return {"line": dag.root_cause or "", "narrative": narrative, "parse_stats": parse_stats,
                "parse_error_text": list(log_chain.parse_errors), "failed": False}

    except ENDPOINT_ERRORS as e:
        return {"line": f"{FAILED_PREFIX} {e}", "narrative": "", "parse_stats": {}, "failed": True}
    except Exception as e:
        print(f"  pipeline crashed on this input, scored as empty: {type(e).__name__}: {e}")
        return {"line": "", "narrative": "", "parse_stats": {}, "failed": False, "error": f"{type(e).__name__}: {e}"}


FAILED_PREFIX = "LogChain failed:"
# The model endpoint, not the system, failed: retry instead of scoring.
ENDPOINT_ERRORS = (ollama.ResponseError, httpx.TransportError, OSError)


def pipeline_failed(preds: dict) -> bool:
    """True for a run the model endpoint broke, flagged or recorded by its error line."""
    return bool(preds.get("failed")) or str(preds.get("line", "")).startswith(FAILED_PREFIX)


def parse_call_failures(preds: dict) -> list:
    """Parse errors that record a model call the endpoint broke (timeout, disconnect, error status).

    The parser answers such a batch with its deterministic handlers and the run still returns a
    narrative, so the output depends on the machine.  A reply the model did give but that could
    not be used (bad JSON, empty) is the system's own answer and is not listed.
    """
    return [e for e in preds.get("parse_error_text", [])
            if (m := re.search(r"LLM parse failed \((\w+)", e)) and m.group(1) not in ("JSONDecodeError", "ValueError")]


PRED_CACHE = Path(__file__).parent / "data" / "predictions_cache.jsonl"


def load_pred_cache() -> Dict[str, dict]:
    """Pipeline predictions shared across judges: every judge must score the
    IDENTICAL prediction text, otherwise inter-judge agreement conflates
    judge disagreement with prediction resampling."""
    cache = {}
    if PRED_CACHE.exists():
        for raw in PRED_CACHE.read_text().splitlines():
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not pipeline_failed(rec["preds"]):
                cache[rec["id"]] = rec["preds"]
    return cache


def run_validation(judge_name: str) -> Dict:
    """Run multi-judge validation."""
    print("=" * 70)
    print(f"MULTI-JUDGE VALIDATION: {judge_name.upper()}")
    print(f"Validating: LogChain Algorithm")
    print("=" * 70)
    
    judge = JudgeClient(judge_name)
    incidents = load_incidents()
    pred_cache = load_pred_cache()
    if pred_cache:
        print(f"Prediction cache: {len(pred_cache)} incidents (shared across judges)")
    
    print(f"Loaded {len(incidents)} incidents\n")
    
    if os.environ.get("SMOKE_TEST"):
        print("🔥 SMOKE TEST MODE ENABLED: Reducing to 5 incidents")
        incidents = incidents[:5]
    
    # Checkpoint/resume: each scored incident is appended to a JSONL file so
    # a crash or restart skips completed work instead of redoing hours of it.
    checkpoint = Path(__file__).parent / "data" / f"checkpoint_{judge_name}.jsonl"
    checkpoint.parent.mkdir(exist_ok=True)
    done: Dict[str, dict] = {}
    if checkpoint.exists():
        for raw in checkpoint.read_text().splitlines():
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            # A checkpointed crashed pipeline is not a score; rerun it.
            if not str(rec.get("prediction_line", "")).startswith(FAILED_PREFIX):
                done[rec["id"]] = rec
        if done:
            print(f"Resuming: {len(done)} incidents already scored in {checkpoint.name}")

    results = {"incidents": [], "by_category": {}, "total_incidents": len(incidents)}

    for idx, incident in enumerate(incidents):
        print(f"[{idx+1}/{len(incidents)}] {incident['id']} ({incident['category']})")

        if incident["id"] in done:
            results["incidents"].append(done[incident["id"]])
            print("  → resumed from checkpoint")
            continue

        preds = pred_cache.get(incident["id"])
        if preds is None:
            preds = run_logchain(incident["logs"])
            if pipeline_failed(preds):
                # Not cached, not checkpointed, not scored: excluded from the
                # means, counted below, and retried on the next run.
                results["incidents"].append({"id": incident["id"], "category": incident["category"],
                                             "avg_score": None, "line_score": None, "pipeline_failed": True,
                                             "error": preds["line"][:200]})
                print(f"  → pipeline failed, excluded: {preds['line'][:120]}")
                continue
            pred_cache[incident["id"]] = preds
            PRED_CACHE.parent.mkdir(exist_ok=True)
            with open(PRED_CACHE, "a") as fh:
                fh.write(json.dumps({"id": incident["id"], "preds": preds}) + "\n")
        line_score = judge.score(preds["line"], incident["root_cause"])
        narrative_score = judge.score(preds["narrative"], incident["root_cause"])

        record = {
            "id": incident["id"],
            "category": incident["category"],
            "prediction": preds["narrative"][:160],
            "prediction_line": preds["line"][:160],
            # Primary metric: the narrative (the system's actual causal
            # claim); the heuristic line rides along as an ablation.
            "avg_score": round(narrative_score, 3) if narrative_score is not None else None,
            "line_score": round(line_score, 3) if line_score is not None else None,
            "correct": (narrative_score or 0) >= 0.7,
            "correct_line": (line_score or 0) >= 0.7,
            "parse_stats": preds.get("parse_stats", {}),
            "parse_error_text": preds.get("parse_error_text", []),
        }
        results["incidents"].append(record)
        with open(checkpoint, "a") as f:
            f.write(json.dumps(record) + "\n")

        ns = "fail" if narrative_score is None else f"{narrative_score:.2f}"
        ls = "fail" if line_score is None else f"{line_score:.2f}"
        print(f"  → narrative: {ns} ({'✓' if record['correct'] else '✗'}) | line: {ls}")

    # Summary — judge-failed incidents (score None) are excluded from
    # accuracy denominators and reported separately.
    scored = [i for i in results["incidents"] if i["avg_score"] is not None]
    scored_line = [i for i in results["incidents"] if i["line_score"] is not None]
    results["pipeline_failures"] = sum(1 for i in results["incidents"] if i.get("pipeline_failed"))
    results["unscored_incidents"] = len(results["incidents"]) - len(scored) - results["pipeline_failures"]

    for inc in scored:
        cat = inc["category"]
        if cat not in results["by_category"]:
            results["by_category"][cat] = {"correct": 0, "total": 0}
        results["by_category"][cat]["total"] += 1
        if inc["correct"]:
            results["by_category"][cat]["correct"] += 1

    def _metrics(rows: list, key: str) -> dict:
        vals = [r[key] for r in rows]
        return {
            "mean_score": round(statistics.mean(vals), 4) if vals else 0,
            "accuracy_at_0.5": round(sum(1 for v in vals if v >= 0.5) / len(vals), 4) if vals else 0,
            "accuracy_at_0.7": round(sum(1 for v in vals if v >= 0.7) / len(vals), 4) if vals else 0,
        }

    results["narrative"] = _metrics(scored, "avg_score")
    results["line"] = _metrics(scored_line, "line_score")
    # Top-level aliases of the two acc@0.7 values.
    results["overall_accuracy"] = results["narrative"]["accuracy_at_0.7"]
    results["overall_accuracy_line"] = results["line"]["accuracy_at_0.7"]
    results["config"] = {
        "pipeline_model": CONFIG["model"],
        "judge_model": CONFIG["judges"][judge_name]["model"],
        "score_threshold": 0.7,
        "dataset": "gated (symptom-only) logs",
        "run_date": datetime.now().isoformat(),
    }
    results["judge"] = judge_name
    
    print(f"\n{'='*70}")
    print(f"RESULTS ({judge_name.upper()}) — narrative: acc@0.7 {results['narrative']['accuracy_at_0.7']*100:.1f}%, "
          f"acc@0.5 {results['narrative']['accuracy_at_0.5']*100:.1f}%, mean {results['narrative']['mean_score']:.3f}")
    print(f"{'':19}line:      acc@0.7 {results['line']['accuracy_at_0.7']*100:.1f}%, "
          f"acc@0.5 {results['line']['accuracy_at_0.5']*100:.1f}%, mean {results['line']['mean_score']:.3f}")
    if results["unscored_incidents"]:
        print(f"  ⚠ {results['unscored_incidents']} incidents unscored (judge failures) — excluded from accuracy")
    if results["pipeline_failures"]:
        print(f"  ⚠ {results['pipeline_failures']} incidents excluded (pipeline crashed) — rerun to retry them")
    print(f"{'='*70}\n")
    
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--judge", choices=["qwen", "claude", "llama", "all"], default="qwen",
                        help="llama: Llama 3.3 70B, open weights, served from LLAMA_HOST")
    args = parser.parse_args()
    
    output_dir = Path(__file__).parent / "data"
    output_dir.mkdir(exist_ok=True)
    
    judges = ["qwen", "claude", "llama"] if args.judge == "all" else [args.judge]

    failed = []
    for j in judges:
        try:
            results = run_validation(j)
            with open(output_dir / f"results_{j}.json", "w") as f:
                json.dump(results, f, indent=2)
        except Exception as e:
            print(f"Judge {j} failed: {e}")
            failed.append(j)
    # Non-zero so run_all.py reports the failure instead of keeping stale results.
    if failed:
        sys.exit(f"judge(s) failed: {', '.join(failed)}")

if __name__ == "__main__":
    main()
