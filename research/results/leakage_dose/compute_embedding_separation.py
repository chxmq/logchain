#!/usr/bin/env python3
"""
Embedding-space leakage separation: a bound on residual leakage.

For every synthetic incident (the 200 incidents with logs_leaky.txt), embed
with nomic-embed-text via local ollama:
  - the leaky v1 logs (logs_leaky.txt)
  - the regenerated symptom-only v2 logs (logs.txt)
  - the ground-truth root cause (ground_truth.json "root_cause")

own_sim(i)    = cosine(log_i, cause_i)
random_sim(i) = mean over j != i of cosine(log_i, cause_j)
separation    = mean_i [ own_sim(i) - random_sim(i) ]

Reported per log version (v1, v2). "Random other causes" is implemented as the
mean similarity to ALL other causes (deterministic; no sampling seed needed).

NOTE ON PROVENANCE: the originally reported +0.235 (leaky) / +0.056 (gated)
numbers were computed ad hoc and no script or result file was kept.
This script is a reconstruction; exact agreement with them depends on
model version and the original (unrecorded) choice of random-cause sampling.

Usage:
  python3 research/results/leakage_dose/compute_embedding_separation.py
Requires: ollama serving nomic-embed-text on localhost:11434.
"""

import json
import math
import urllib.request
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
INCIDENT_DIR = REPO_ROOT / "research" / "data" / "real_incidents"
OUT = Path(__file__).resolve().parent / "embedding_separation.json"
OLLAMA_URL = "http://localhost:11434/api/embeddings"
MODEL = "nomic-embed-text"


def embed(text: str) -> list:
    payload = json.dumps({"model": MODEL, "prompt": text}).encode()
    req = urllib.request.Request(
        OLLAMA_URL, data=payload, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())["embedding"]


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb)


def main():
    incidents = []
    for folder in sorted(INCIDENT_DIR.glob("incident_*")):
        v1 = folder / "logs_leaky.txt"
        v2 = folder / "logs.txt"
        gt_file = folder / "ground_truth.json"
        if not (v1.exists() and v2.exists() and gt_file.exists()):
            continue
        gt = json.loads(gt_file.read_text())
        incidents.append((folder.name, gt["root_cause"], v1.read_text(), v2.read_text()))

    print(f"embedding {len(incidents)} incidents x (cause, v1 log, v2 log) ...")
    cause_emb = [embed(c) for _, c, _, _ in incidents]
    v1_emb = [embed(t) for _, _, t, _ in incidents]
    v2_emb = [embed(t) for _, _, _, t in incidents]

    per_incident = []
    for i, (iid, _, _, _) in enumerate(incidents):
        others = [j for j in range(len(incidents)) if j != i]
        row = {"incident_id": iid}
        for name, embs in (("v1", v1_emb), ("v2", v2_emb)):
            own = cosine(embs[i], cause_emb[i])
            rnd = sum(cosine(embs[i], cause_emb[j]) for j in others) / len(others)
            row[f"{name}_own_sim"] = round(own, 6)
            row[f"{name}_random_sim"] = round(rnd, 6)
            row[f"{name}_separation"] = round(own - rnd, 6)
        per_incident.append(row)

    def mean(key):
        return sum(r[key] for r in per_incident) / len(per_incident)

    summary = {
        "v1_mean_own_sim": round(mean("v1_own_sim"), 4),
        "v1_mean_random_sim": round(mean("v1_random_sim"), 4),
        "v1_separation": round(mean("v1_separation"), 4),
        "v2_mean_own_sim": round(mean("v2_own_sim"), 4),
        "v2_mean_random_sim": round(mean("v2_random_sim"), 4),
        "v2_separation": round(mean("v2_separation"), 4),
        "n": len(per_incident),
    }

    result = {
        "metadata": {
            "description": (
                "Embedding-space own-cause vs random-cause similarity separation for "
                "leaky v1 logs vs symptom-only v2 logs, nomic-embed-text via local "
                "ollama. random_sim is the mean cosine similarity to all other "
                "incidents' root causes (deterministic leave-one-out mean, not a "
                "sampled subset). Reconstruction of the originally reported +0.235/+0.056; "
                "the original computation kept no artifact."
            ),
            "model": MODEL,
            "generated": str(date.today()),
            "generated_by": "research/results/leakage_dose/compute_embedding_separation.py",
        },
        "summary": summary,
        "per_incident": per_incident,
    }
    OUT.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
