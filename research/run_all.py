#!/usr/bin/env python3
"""
Master Script: Run All LogChain Experiments

This script runs all experiments sequentially with robust error handling.
If an experiment fails, it logs the error and continues to the next one.
Results are saved in timestamped folders for each experiment run.

Usage:
    python research/run_all.py [--resume-from EXPERIMENT_NUM] [--skip SKIP_LIST]

Examples:
    python research/run_all.py                    # Run all experiments
    python research/run_all.py --list-only        # The sixteen experiments
    python research/run_all.py --resume-from 5    # Resume from experiment 5 (in run order)
    python research/run_all.py --skip 4,7         # Skip experiments 4 and 7

Not run from here, because each needs several model endpoints or one run per
judge family: the model phases of experiments/withheld_cause (driver: its
run_all.sh), experiments/same_generator, experiments/same_family, and of
experiments/cause_masking, experiments/repeat_generation and experiments/meaning_check
(see their docstrings), experiments/outside_datasets
(needs the two downloaded datasets; see its README), and the two tools every such run shares:
tools/write_narratives.py (the pipeline narratives, stored in full) and
tools/judge_tables.py (one judging session per judge and table).
"""

import os
import sys
import json
import time
import subprocess
import argparse
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional

# `python research/run_all.py` puts research/ on sys.path; there is no
# `research` package to import from.
from check_prerequisites import check_experiment_prereqs

# Project root
PROJECT_ROOT = Path(__file__).parent.parent
EXPERIMENTS_DIR = PROJECT_ROOT / "research" / "experiments"
RESULTS_BASE = PROJECT_ROOT / "research" / "results"
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11435")

# The sixteen experiments.  Each runs its steps (script, arguments) in order from its own folder.
EXPERIMENTS = [
    {
        "num": 1,
        "name": "Positive control",
        "dir": "positive_control",
        "steps": [("analyze_inflation.py", []),   # read the scores stored under research/results/;
                  ("compute_dose_response.py", [])],  # the narratives and the judging: tools/write_narratives.py, tools/judge_tables.py
        "description": "The pipeline on the leaky and gated logs, all arms and readers judged in one session per judge; inflation ratios and differences with bootstrap CIs",
        "estimated_time_min": 1,
        "requires": [],
    },
    {
        "num": 2,
        "name": "Simple readers",
        "dir": "simple_readers",
        "steps": [("run_experiment.py", [])],
        "description": "Reasoning-free line extractors on the same leaky/gated pairs",
        "estimated_time_min": 30,
        "requires": ["real_incidents data"],
        "optional": ["ANTHROPIC_API_KEY"],
    },
    {
        "num": 3,
        "name": "Larger readers",
        "dir": "larger_readers",
        "steps": [("run_experiment.py", ["--system", "claude"]),  # Claude Haiku 5.5, Anthropic API
                  ("run_experiment.py", ["--system", "llama"])],  # Llama-3.3-70B, open weights (LLAMA_HOST)
        "description": "Zero-shot RCA by two larger models on the same leaky/gated pairs",
        "estimated_time_min": 60,
        "requires": ["real_incidents data"],
        "optional": ["ANTHROPIC_API_KEY", "LLAMA_HOST"],
    },
    {
        "num": 4,
        "name": "Self-retrieval",
        "dir": "self_retrieval",
        "steps": [("run_experiment.py", [])],
        "description": "Knowledge-base self-retrieval accuracy under decoy contamination",
        "estimated_time_min": 45,
        "requires": ["ollama", "nomic-embed-text", "chromadb", "real_incidents data"],
    },
    {
        "num": 5,
        "name": "Same generator",
        "dir": "same_generator",
        "steps": [],  # its phases need three model endpoints: run them from the folder (see its README)
        "description": "Answer-conditioned logs from the gated arm's generator; the primary estimate of the inflation",
        "estimated_time_min": 0,
        "requires": [],
    },
    {
        "num": 6,
        "name": "Withheld cause",
        "dir": "withheld_cause",
        "steps": [("run_experiment.py", ["--phase", "agg"])],  # the model phases run from its run_all.sh
        "description": "Logs generated from a context that never contains the root cause (aggregation of the stored phases)",
        "estimated_time_min": 1,
        "requires": [],
    },
    {
        "num": 7,
        "name": "Same family",
        "dir": "same_family",
        "steps": [],  # generation, a judging session over both arms, aggregation: run them from the folder (see its docstring)
        "description": "Same-family vs cross-family generated logs, same pipeline",
        "estimated_time_min": 0,
        "requires": [],
    },
    {
        "num": 8,
        "name": "Accuracy",
        "dir": "accuracy",
        "steps": [("run_experiment.py", ["--judge", "all"])],  # qwen, claude, llama (Llama 3.3 70B, LLAMA_HOST)
        "description": "Pipeline RCA accuracy on the gated benchmark under three LLM judges",
        "estimated_time_min": 180,
        "requires": ["ollama", "qwen3:32b", "real_incidents data"],
        "optional": ["ANTHROPIC_API_KEY", "LLAMA_HOST"],
    },
    {
        "num": 9,
        "name": "Baselines",
        "dir": "baselines",
        "steps": [("run_experiment.py", ["--judge", "all"]),
                  ("run_conditions.py", [])],
        "description": "Zero-shot vs pipeline vs pipeline+RAG on all 250 incidents, cross-judged",
        "estimated_time_min": 270,
        "requires": ["ollama", "llama3.2:3b", "chromadb", "real_incidents data"],
        "optional": ["ANTHROPIC_API_KEY", "LLAMA_HOST"],
    },
    {
        "num": 10,
        "name": "RCAEval",
        "dir": "rcaeval",
        "steps": [("run_experiment.py", [])],
        "description": "Service-ranking Avg@5 on RCAEval real telemetry (no LLM; "
                       "requires the archives named in research/data/rcaeval/README.md)",
        "estimated_time_min": 45,
        "requires": ["rcaeval zips"],
    },
    {
        "num": 11,
        "name": "Human evaluation",
        "dir": "human_evaluation",
        "steps": [("analyze_human_eval.py", []), ("judge_vs_rater_agreement.py", [])],
        "description": "Agreement among three raters and between raters and the LLM judges",
        "estimated_time_min": 2,
        "requires": [],
    },
    {
        "num": 12,
        "name": "Parser",
        "dir": "parser",
        "steps": [("run_experiment.py", []),
                  ("latency_profiling.py", [])],
        "description": "LLM parsing accuracy on LogHub (BGL, HDFS) and the end-to-end latency breakdown",
        "estimated_time_min": 250,
        "requires": ["ollama", "llama3.2:3b", "chromadb", "loghub data"],
    },
    {
        "num": 13,
        "name": "Cause masking",
        "dir": "cause_masking",
        "steps": [("run_experiment.py", ["--phase", "agg"]),  # masking, narratives and judging run from the folder (see its README)
                  ("other_words_control.py", ["--phase", "agg"])],
        "description": "The leaky logs with the cause's words masked, about as many other words masked, or the cause's lines removed: the share of the leaky-minus-gated gap each removes",
        "estimated_time_min": 1,
        "requires": [],
    },
    {
        "num": 14,
        "name": "Outside datasets",
        "dir": "outside_datasets",
        "steps": [],  # needs the two downloaded datasets as arguments: run it from the folder (see its README)
        "description": "The evidence audit (E, the gate, banned phrases, shuffled pairing) on SLS-Bench and CloudAnoBench, next to the leaky, gated and real logs",
        "estimated_time_min": 1,
        "requires": [],
    },
    {
        "num": 15,
        "name": "Repeated generation",
        "dir": "repeat_generation",
        "steps": [("run_experiment.py", ["--phase", "agg"])],  # logs, narratives and judging run from the folder (see its docstring)
        "description": "Three new draws of the leaky logs of 50 incidents: does the gap depend on one draw?",
        "estimated_time_min": 1,
        "requires": [],
    },
    {
        "num": 16,
        "name": "Meaning check",
        "dir": "meaning_check",
        "steps": [("run_experiment.py", ["--phase", "agg"])],  # the 850 Claude calls run from the folder (see its docstring)
        "description": "Claude Haiku 5.5 asked whether a log states its cause in other words; not sensitive enough to conclude from",
        "estimated_time_min": 1,
        "requires": [],
    },
]

# No experiment here needs the output of another one's run; each reads the stored results.
RUN_ORDER = [8, 1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15, 16]
assert sorted(RUN_ORDER) == [e["num"] for e in EXPERIMENTS] == list(range(1, 17))

@dataclass
class RunReport:
    run_id: str
    start_time: str
    experiments: list = field(default_factory=list)
    total_time_seconds: float = 0.0
    successful: int = 0
    failed: int = 0
    skipped: int = 0
    end_time: str | None = None

RUN_ID = datetime.now().strftime("%Y%m%d_%H%M%S")
RUN_LOG: list[str] = []
SUMMARY = RunReport(run_id=RUN_ID, start_time=datetime.now().isoformat())


def log(message: str, level: str = "INFO"):
    """Log message with timestamp."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_entry = f"[{timestamp}] [{level}] {message}"
    print(log_entry)
    RUN_LOG.append(log_entry)
    return log_entry


def check_prerequisites(exp: Dict) -> tuple[bool, List[str]]:
    """Check if prerequisites for experiment are met via shared checker."""
    ok, missing = check_experiment_prereqs(exp.get("requires", []))
    for opt_req in exp.get("optional", []):
        if opt_req not in os.environ:
            log(f"⚠ Optional requirement '{opt_req}' not set (experiment may have limited functionality)", "WARN")
    return ok, missing


def run_experiment(exp: Dict, results_dir: Path) -> Dict:
    """Run every step of one experiment; stop at its first failing step."""
    exp_num = exp["num"]
    exp_name = exp["name"]
    exp_dir = EXPERIMENTS_DIR / exp["dir"]

    log(f"\n{'='*80}")
    log(f"EXPERIMENT {exp_num}: {exp_name}")
    log(f"{'='*80}")
    log(f"Description: {exp['description']}")
    log(f"Estimated time: {exp['estimated_time_min']} minutes")
    log(f"Directory: {exp_dir}")

    if not exp["steps"]:
        log("Nothing to run here (see the README or the script's docstring in the folder)")
        return {"num": exp_num, "name": exp_name, "status": "skipped",
                "reason": "no script", "duration_seconds": 0}

    log("Checking prerequisites...")
    prerequisites_ok, missing = check_prerequisites(exp)
    if not prerequisites_ok:
        error_msg = f"Prerequisites not met: {', '.join(missing)}"
        log(f"❌ SKIPPING: {error_msg}", "ERROR")
        return {"num": exp_num, "name": exp_name, "status": "skipped",
                "error": error_msg, "duration_seconds": 0}
    log("✓ Prerequisites met")

    exp_results_dir = results_dir / exp["dir"]
    exp_results_dir.mkdir(parents=True, exist_ok=True)
    start_time = time.time()
    try:
        for i, (script, script_args) in enumerate(exp["steps"], 1):
            script_path = exp_dir / script
            log(f"Running: python {script_path} {' '.join(script_args)}")
            # No timeout - let experiments run to completion
            result = subprocess.run(
                [sys.executable, str(script_path)] + script_args,
                capture_output=True,
                text=True,
                cwd=exp_dir,
                env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT), "SMOKE_TEST": "1" if os.environ.get("SMOKE_TEST") else ""},
            )
            tag = f"{i}_{Path(script).stem}"
            (exp_results_dir / f"{tag}.stdout.txt").write_text(result.stdout)
            (exp_results_dir / f"{tag}.stderr.txt").write_text(result.stderr)
            if result.returncode != 0:
                duration = time.time() - start_time
                error_msg = f"{script} exited with code {result.returncode}"
                log(f"❌ FAILED: {error_msg}", "ERROR")
                log(f"Stderr: {result.stderr[:500]}", "ERROR")
                (exp_results_dir / "error.json").write_text(json.dumps({
                    "step": tag,
                    "returncode": result.returncode,
                    "stderr": result.stderr,
                    "stdout": result.stdout[:1000],  # First 1000 chars
                }, indent=2))
                return {"num": exp_num, "name": exp_name, "status": "failed", "error": error_msg,
                        "duration_seconds": duration, "returncode": result.returncode}

        duration = time.time() - start_time
        log(f"✓ Experiment {exp_num} completed successfully in {duration/60:.1f} minutes")

        # Copy experiment results if they exist
        exp_data_dir = exp_dir / "data"
        if exp_data_dir.exists():
            import shutil
            for result_file in exp_data_dir.glob("*"):
                if result_file.is_file() and not result_file.name.startswith("."):
                    shutil.copy2(result_file, exp_results_dir / result_file.name)
                    log(f"  Copied result file: {result_file.name}")

        return {"num": exp_num, "name": exp_name, "status": "success", "duration_seconds": duration,
                "output_files": [f.name for f in exp_results_dir.glob("*") if f.is_file()]}

    except Exception as e:
        duration = time.time() - start_time
        error_msg = f"Unexpected error: {str(e)}"
        error_trace = traceback.format_exc()
        log(f"❌ ERROR: {error_msg}", "ERROR")
        log(f"Traceback: {error_trace}", "ERROR")
        (exp_results_dir / "error.json").write_text(json.dumps({
            "error": str(e),
            "traceback": error_trace,
        }, indent=2))
        return {"num": exp_num, "name": exp_name, "status": "error", "error": error_msg,
                "duration_seconds": duration}


def save_summary(results_dir: Path):
    """Save run summary."""
    SUMMARY.end_time = datetime.now().isoformat()
    SUMMARY.total_time_seconds = sum(exp.get("duration_seconds", 0) for exp in SUMMARY.experiments)
    SUMMARY.successful = sum(1 for exp in SUMMARY.experiments if exp["status"] == "success")
    SUMMARY.failed = sum(1 for exp in SUMMARY.experiments if exp["status"] in ["failed", "error", "timeout"])
    SUMMARY.skipped = sum(1 for exp in SUMMARY.experiments if exp["status"] == "skipped")
    
    # Save summary JSON
    summary_file = results_dir / "summary.json"
    summary_file.write_text(json.dumps(SUMMARY.__dict__, indent=2))
    
    # Save log
    log_file = results_dir / "run.log"
    log_file.write_text("\n".join(RUN_LOG))
    
    # Print summary
    log("\n" + "="*80)
    log("RUN SUMMARY")
    log("="*80)
    log(f"Run ID: {RUN_ID}")
    log(f"Total time: {SUMMARY.total_time_seconds/60:.1f} minutes")
    log(f"Successful: {SUMMARY.successful}")
    log(f"Failed: {SUMMARY.failed}")
    log(f"Skipped: {SUMMARY.skipped}")
    log(f"Results directory: {results_dir}")
    log("="*80)


def main():
    parser = argparse.ArgumentParser(description="Run all LogChain experiments")
    parser.add_argument(
        "--resume-from",
        type=int,
        help="Resume from experiment number (skip the ones before it in run order)",
    )
    parser.add_argument(
        "--skip",
        type=str,
        help="Comma-separated list of experiment numbers to skip (e.g., '4,7')",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="List all experiments and exit",
    )
    
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run in smoke test mode (minimal data, fast verify)",
    )
    
    args = parser.parse_args()
    
    if args.smoke:
        os.environ["SMOKE_TEST"] = "1"
        log("🔥 RUNNING IN SMOKE TEST MODE (Minimal data for fast verification) 🔥")
    
    # List experiments if requested
    if args.list_only:
        print("\nAvailable Experiments:")
        print("="*80)
        for exp in EXPERIMENTS:
            print(f"{exp['num']:2d}. {exp['name']:30s} ({exp['estimated_time_min']:3d} min) - {exp['description']}")
        print("="*80)
        return
    
    # Parse skip list
    skip_list = []
    if args.skip:
        skip_list = [int(x.strip()) for x in args.skip.split(",")]
    
    # Create results directory
    results_dir = RESULTS_BASE / RUN_ID
    results_dir.mkdir(parents=True, exist_ok=True)
    
    log(f"Starting experiment run: {RUN_ID}")
    log(f"Results will be saved to: {results_dir}")
    
    # Determine which experiments to run
    experiments_to_run = []
    start_idx = 0
    
    by_num = {exp["num"]: exp for exp in EXPERIMENTS}
    if args.resume_from:
        start_idx = RUN_ORDER.index(args.resume_from) if args.resume_from in RUN_ORDER else 0
        log(f"Resuming from experiment {args.resume_from} (position {start_idx + 1} in run order {RUN_ORDER})")
    
    for i, exp in enumerate(by_num[n] for n in RUN_ORDER):
        if i < start_idx:
            continue
        if exp["num"] in skip_list:
            log(f"Skipping experiment {exp['num']} (--skip flag)")
            SUMMARY.experiments.append({
                "num": exp["num"],
                "name": exp["name"],
                "status": "skipped",
                "reason": "user requested skip",
            })
            continue
        experiments_to_run.append(exp)
    
    log(f"Will run {len(experiments_to_run)} experiments")
    total_estimated_time = sum(exp["estimated_time_min"] for exp in experiments_to_run)
    log(f"Estimated total time: {total_estimated_time} minutes ({total_estimated_time/60:.1f} hours)")
    
    # Run experiments
    for exp in experiments_to_run:
        result = run_experiment(exp, results_dir)
        SUMMARY.experiments.append(result)
        
        # Brief pause between experiments
        time.sleep(2)
    
    # Save summary
    save_summary(results_dir)
    
    # Exit with error code if any failed
    if SUMMARY.failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
