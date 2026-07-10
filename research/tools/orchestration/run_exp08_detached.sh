#!/bin/bash
cd ~/GraphRCA
set -a; source .env; set +a
export OLLAMA_HOST=https://chxmq--graphrca-ollama-serve.modal.run
cd research/experiments/rag_real_world
exec caffeinate -i uv run --with ollama --with openai --with groq --with chromadb python run_experiment.py --judge all >> ../../../exp08_250_run.log 2>&1
