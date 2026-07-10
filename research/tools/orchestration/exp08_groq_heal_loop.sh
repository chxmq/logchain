#!/bin/bash
# Heal loop for exp08 groq: rerun until all triples complete or no progress.
# Strips None-score records from the checkpoint between attempts because
# resume treats any checkpointed record (even judge-failed) as done.
cd ~/GraphRCA; set -a; source .env; set +a
export OLLAMA_HOST=https://chxmq--graphrca-ollama-serve.modal.run
CK=research/experiments/rag_real_world/data/checkpoint_groq.jsonl
prev=0
for attempt in 1 2 3 4 5; do
  python3 - "$CK" <<'EOF'
import json, sys
path = sys.argv[1]
kept, dropped = [], 0
for l in open(path):
    try: r = json.loads(l)
    except: continue
    if all(r.get(k) is not None for k in ['zero_shot_score','baseline_score','rag_score']):
        kept.append(l)
    else:
        dropped += 1
open(path, 'w').writelines(kept)
print(f"attempt prep: kept {len(kept)}, dropped {dropped}", flush=True)
EOF
  n=$(wc -l < "$CK")
  if [ "$n" -ge 250 ]; then echo "COMPLETE at $n"; break; fi
  if [ "$attempt" -gt 1 ] && [ "$n" -le "$prev" ]; then echo "NO PROGRESS ($prev -> $n), stopping"; break; fi
  prev=$n
  echo "=== attempt $attempt (complete: $n/250) ==="
  # warm the embedding endpoint before the fragile KB-init phase
  curl -s --max-time 120 $OLLAMA_HOST/api/embeddings -d '{"model":"nomic-embed-text","prompt":"warmup"}' -o /dev/null
  (cd research/experiments/rag_real_world && caffeinate -i uv run --with ollama --with openai --with groq --with chromadb python run_experiment.py --judge groq)
done
python3 - "$CK" <<'EOF'
import json, sys
recs = [json.loads(l) for l in open(sys.argv[1])]
comp = sum(1 for r in recs if all(r.get(k) is not None for k in ['zero_shot_score','baseline_score','rag_score']))
print(f"FINAL: {len(recs)} records, {comp} complete triples")
EOF
