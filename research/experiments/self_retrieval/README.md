# Self-retrieval

Indexes the organization, category and root cause of every incident in a
ChromaDB collection, adds up to 1,000 decoy documents, and asks whether the first
1,000 characters of an incident's logs retrieve its own document in the top five. The queries are the 200 synthetic incidents, each
asked with its gated logs and with its leaky logs against the same collection.

```bash
OLLAMA_HOST=... python run_experiment.py     # needs nomic-embed-text
```

Output: `data/noise_sensitivity.json` (gated logs) and
`data/noise_sensitivity_leaky.json`: top-5 accuracy per decoy count and each
query's hit or miss. The committed copies are in
`research/results/self_retrieval/`.
