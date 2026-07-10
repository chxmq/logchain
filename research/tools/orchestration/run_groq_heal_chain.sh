#!/bin/bash
# Overnight chain: retry the exp08 groq judge every 30 min until either
# all 250 triples complete or we've made no progress across 3 consecutive
# tries with a full sleep between them (real daily-quota exhaustion, not
# a rolling window). Then rebuild results JSON, re-snapshot, rerun stats
# and figures.  Progress: ~/GraphRCA/research/tools/orchestration/PIPELINE_STATUS
S=~/GraphRCA/research/tools/orchestration/PIPELINE_STATUS
CK=~/GraphRCA/research/experiments/rag_real_world/data/checkpoint_groq.jsonl
log(){ echo "$(date '+%H:%M') $1" >> "$S"; }
cd ~/GraphRCA

complete_count() {
  python3 -c "
import json
recs=[json.loads(l) for l in open('$CK')]
print(sum(1 for r in recs if all(r.get(k) is not None for k in ['zero_shot_score','baseline_score','rag_score'])))
"
}

log "groq heal chain armed (polling every 30min, stops on completion or 3 stalled tries)"
stall=0
prev=$(complete_count)
for attempt in $(seq 1 20); do
  n=$(complete_count)
  if [ "$n" -ge 250 ]; then log "groq COMPLETE at $n/250"; break; fi
  log "attempt $attempt: $n/250 complete, running heal loop"
  caffeinate -i ./research/tools/orchestration/exp08_groq_heal_loop.sh >> archive/run_logs/exp08_groq_heal.log 2>&1
  n=$(complete_count)
  if [ "$n" -le "$prev" ]; then
    stall=$((stall+1))
    log "no progress ($prev -> $n), stall count $stall/3"
    if [ "$stall" -ge 3 ]; then log "3 stalled tries, giving up at $n/250"; break; fi
  else
    stall=0
  fi
  prev=$n
  if [ "$n" -ge 250 ]; then log "groq COMPLETE at $n/250"; break; fi
  sleep 1800
done

log "rebuilding results JSON from checkpoint"
python3 - <<'EOF'
import json, statistics
base = 'research/experiments/rag_real_world/data'
recs = [json.loads(l) for l in open(f'{base}/checkpoint_groq.jsonl')]
out = {'judge': 'groq', 'tests': recs}
for arm in ['zero_shot', 'baseline', 'rag']:
    vals = [r[f'{arm}_score'] for r in recs if r.get(f'{arm}_score') is not None]
    out[arm] = vals
    out[f'{arm}_avg'] = round(statistics.mean(vals), 4)
json.dump(out, open(f'{base}/rag_comparison_groq.json', 'w'), indent=2)
comp = sum(1 for r in recs if all(r.get(f'{a}_score') is not None for a in ['zero_shot', 'baseline', 'rag']))
print(f'groq rebuilt: {len(recs)} records, {comp} complete')
EOF
cp research/experiments/rag_real_world/data/rag_comparison_groq.json research/results/rag_real_world/
log "stats + figures"
uv run --with scipy python research/tools/analyze_results.py > /dev/null 2>&1
(cd research/paper && uv run --with matplotlib --with scipy python make_figures.py > /dev/null 2>&1)
log "GROQ HEAL CHAIN DONE — update tab:conditions Llama row, helped/hurt counts, pooled p-values in access.tex from research/tools/reports/analysis_report.md, then recompile"
