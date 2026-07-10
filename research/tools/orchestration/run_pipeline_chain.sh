#!/bin/bash
# Autonomous chain: exp08 finish -> healing pass -> exp11 -> exp05 -> stats.
# Progress: ~/GraphRCA/research/tools/orchestration/PIPELINE_STATUS
S=~/GraphRCA/research/tools/orchestration/PIPELINE_STATUS
log(){ echo "$(date '+%H:%M') $1" >> $S; }
cd ~/GraphRCA; set -a; source .env; set +a
export OLLAMA_HOST=https://chxmq--graphrca-ollama-serve.modal.run
log "chain started; waiting for exp08 to finish"
while pgrep -f "rag_real_world/run_experiment.py" >/dev/null; do sleep 60; done
log "exp08 main run ended; healing pass (fills timeout gaps, all judges)"
(cd research/experiments/rag_real_world && caffeinate -i uv run --with ollama --with openai --with groq --with chromadb python run_experiment.py --judge all >> ../../../archive/run_logs/exp08_250_run.log 2>&1)
log "exp08 COMPLETE"
log "exp11 positive control starting (fresh, pairs with new exp07 scores)"
rm -f research/experiments/positive_control/data/checkpoint.jsonl
(cd research/experiments/positive_control && caffeinate -i uv run --with ollama --with openai python run_experiment.py >> ../../../archive/run_logs/exp11_250_run.log 2>&1)
log "exp11 COMPLETE"
log "exp05 noise/KB rerun starting"
(cd research/experiments/noise_sensitivity && caffeinate -i uv run --with ollama --with chromadb python run_experiment.py >> ../../../archive/run_logs/exp05_250_run.log 2>&1)
log "exp05 COMPLETE"
log "statistics (analyze_results.py)"
uv run --with scipy python research/tools/analyze_results.py > /dev/null 2>&1
log "ALL DONE — stats in research/tools/reports/analysis_report.md"
