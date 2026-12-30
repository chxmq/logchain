#!/usr/bin/env bash
# Driver for the withheld-cause control.  The three model endpoints come from
# MODAL_GEN_HOST / MODAL_QWEN_HOST / MODAL_LLAMA_HOST in the repository-root .env.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-python}"     # the interpreter of the environment this is started from; PY=... overrides
set -a; source ../.env; set +a
export GEN_HOST="${MODAL_GEN_HOST:?set MODAL_GEN_HOST in .env}"
export OLLAMA_HOST=$GEN_HOST
export QWEN_HOST="${MODAL_QWEN_HOST:?set MODAL_QWEN_HOST in .env}"
export LLAMA_HOST="${MODAL_LLAMA_HOST:?set MODAL_LLAMA_HOST in .env}"
while pgrep -f "withheld_cause/run_experiment.py --phase gen" >/dev/null; do sleep 20; done
$PY experiments/withheld_cause/run_experiment.py --phase gen        # resumes; no-op when complete
$PY experiments/withheld_cause/run_experiment.py --phase pipeline
$PY experiments/withheld_cause/run_experiment.py --phase judge --judge claude
$PY experiments/withheld_cause/run_experiment.py --phase judge --judge qwen &
$PY experiments/withheld_cause/run_experiment.py --phase judge --judge llama &
wait
$PY experiments/withheld_cause/run_experiment.py --phase agg
