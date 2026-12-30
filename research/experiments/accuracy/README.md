# Accuracy

Runs the LogChain pipeline on every incident's logs and scores its narrative
against the documented root cause with three independent LLM judges.

| Judge | Model | API |
|-------|-------|-----|
| `qwen` | Qwen3 32B | Ollama (`QWEN_HOST`, else `OLLAMA_HOST`) |
| `claude` | Claude Haiku 5.5 | Anthropic (`ANTHROPIC_API_KEY`; `CLAUDE_MODEL` overrides the model id) |
| `llama` | Llama-3.3-70B, open weights | Ollama (`LLAMA_HOST`, else `OLLAMA_HOST`) |

```bash
python run_experiment.py --judge qwen    # default
python run_experiment.py --judge all     # every judge scores the same cached predictions
```

Output: `data/results_<judge>.json` and resumable checkpoints. The frozen
predictions and judgments the paper reports are in
`research/results/accuracy/`. The cap of 3,072 output tokens per parsing call
(`OLLAMA_PARSE_MAX_TOKENS=3072`) was switched on during that run, at 07:19 on
29 November 2026: the 27 rows of `predictions.jsonl` with a later `date` ran
with it, the other 223 without it.

The same pipeline, with every narrative stored in full, and the judging of the
narrative and of the heuristic line in one session per judge:

```bash
RESULTS_DIR=... python ../../tools/write_narratives.py --set gated      # predictions.jsonl (--set repeat: a second run)
RESULTS_DIR=... python ../../tools/judge_tables.py --table accuracy --judge claude   # also qwen, llama: judged_<judge>.jsonl
RESULTS_DIR=... python ../../tools/judge_tables.py --table accuracy --assemble    # judgments.jsonl, condition_c2.json
```
