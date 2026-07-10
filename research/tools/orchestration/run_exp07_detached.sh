#!/bin/bash
cd ~/GraphRCA
set -a; source .env; set +a
export OLLAMA_HOST=https://chxmq--graphrca-ollama-serve.modal.run
cd research/experiments/multi_judge_validation
exec caffeinate -i uv run --with ollama --with openai --with groq python run_experiment.py --judge all >> ../../../exp07_250_run.log 2>&1
