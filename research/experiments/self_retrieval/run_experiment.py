#!/usr/bin/env python3
"""
===============================================================================
LogChain Noise Sensitivity Test
===============================================================================

Tests RAG retrieval accuracy with increasing noise levels (decoy documents).
This measures how well the system maintains retrieval quality as the corpus grows.

The queries are the 200 synthetic incidents, each asked twice against the same
knowledge base (all 250 incidents plus the decoys): once with its gated logs
and once with its leaky logs.  Every query's hit or miss is stored, so the two
arms can be compared incident by incident.

Usage:
    python run_experiment.py        # data/noise_sensitivity.json (gated), noise_sensitivity_leaky.json
    (RESULTS_DIR moves both files to $RESULTS_DIR/self_retrieval/)

Requirements:
    - Ollama with nomic-embed-text
    - SQLite >= 3.35.0 (for ChromaDB)
"""

import os
import sys
import json
import random
import logging
import statistics
from pathlib import Path
from datetime import datetime

# Setup paths
SCRIPT_DIR = Path(__file__).parent.absolute()
PROJECT_ROOT = SCRIPT_DIR.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ============================================================================
# CONFIGURATION
# ============================================================================

SMOKE_TEST = os.environ.get("SMOKE_TEST", "").lower() in ("1", "true", "yes")

CONFIG = {
    "ollama_host": os.environ.get("OLLAMA_HOST", "http://localhost:11435"),
    "embed_model": "nomic-embed-text",
    "incident_dir": PROJECT_ROOT / "data" / "real_incidents",
    "log_dir": SCRIPT_DIR / "data",
    "results_dir": (Path(os.environ["RESULTS_DIR"]) / "self_retrieval" if os.environ.get("RESULTS_DIR")
                    else SCRIPT_DIR / "data"),
    "target_decoys": 1000,
    "test_incidents": None if not SMOKE_TEST else 5,   # None: every incident that has both arms (200)
    "noise_levels": [0, 100, 250, 500, 750, 1000] if not SMOKE_TEST else [0, 100],
    "random_seed": 42,
}

# arm -> the incident field its query is taken from, and the file its results go to
ARMS = {"gated": ("logs", "noise_sensitivity.json"), "leaky": ("leaky_logs", "noise_sensitivity_leaky.json")}

# ============================================================================
# LOGGING
# ============================================================================

def setup_logging() -> logging.Logger:
    CONFIG["results_dir"].mkdir(parents=True, exist_ok=True)
    CONFIG["log_dir"].mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("NoiseTest")
    logger.setLevel(logging.DEBUG)
    logger.handlers = []
    
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter('%(asctime)s | %(message)s', datefmt='%H:%M:%S'))
    logger.addHandler(ch)
    
    fh = logging.FileHandler(CONFIG["log_dir"] / "noise_test_log.txt", mode='a')
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter('%(asctime)s | %(levelname)-8s | %(message)s'))
    logger.addHandler(fh)
    
    return logger

# ============================================================================
# DATA LOADING
# ============================================================================

def load_incidents(logger) -> list:
    """Load all incidents from the data directory."""
    incidents = []
    incident_dir = CONFIG["incident_dir"]
    
    for folder in sorted(incident_dir.glob("incident_*")):
        if not folder.is_dir():
            continue
        gt_file = folder / "ground_truth.json"
        meta_file = folder / "metadata.json"
        logs_file = folder / "logs.txt"
        leaky_file = folder / "logs_leaky.txt"
        postmortem_file = folder / "postmortem.md"
        
        if gt_file.exists():
            try:
                with open(gt_file) as fp:
                    gt = json.load(fp)
                
                meta = {}
                if meta_file.exists():
                    with open(meta_file) as fp:
                        meta = json.load(fp)
                
                logs = ""
                if logs_file.exists():
                    logs = logs_file.read_text()
                
                postmortem = ""
                if postmortem_file.exists():
                    postmortem = postmortem_file.read_text()
                
                data = {
                    "id": folder.name,
                    "root_cause": gt.get("root_cause", ""),
                    "category": gt.get("category", meta.get("category", "Unknown")),
                    "company": meta.get("company", "Unknown"),
                    "logs": logs,
                    "leaky_logs": leaky_file.read_text() if leaky_file.exists() else "",
                    "postmortem": postmortem
                }
                incidents.append(data)
            except Exception as e:
                logger.warning(f"Failed to load {folder}: {e}")
    
    logger.info(f"Loaded {len(incidents)} incidents")
    return incidents


def generate_decoys(incidents: list, target: int) -> list:
    """Generate decoy documents by mixing incident data."""
    decoys = []
    random.seed(CONFIG["random_seed"])
    
    while len(decoys) < target:
        i1, i2 = random.sample(incidents, 2)
        decoy = {
            "title": f"Mixed: {i1.get('company', 'Unknown')} + {i2.get('company', 'Unknown')}",
            "content": f"{i1.get('postmortem', '')[:500]} ... {i2.get('root_cause', '')}",
            "is_decoy": True
        }
        decoys.append(decoy)
    
    return decoys


_EMBEDDINGS: dict = {}   # text -> embedding: each knowledge-base document is embedded once, not once per noise level


def get_embedding(ollama_client, text: str) -> list:
    """Get embedding from Ollama."""
    text = text[:2000]
    if text not in _EMBEDDINGS:
        _EMBEDDINGS[text] = ollama_client.embeddings(model=CONFIG["embed_model"], prompt=text)["embedding"]
    return _EMBEDDINGS[text]

# ============================================================================
# NOISE SENSITIVITY TEST
# ============================================================================

def run_noise_test(logger, ollama_client, incidents: list) -> dict:
    """Test RAG accuracy with increasing noise levels."""
    import chromadb
    
    logger.info("=" * 70)
    logger.info("NOISE SENSITIVITY TEST")
    if SMOKE_TEST:
        logger.info("🔥 SMOKE TEST MODE - Reduced dataset")
    logger.info("=" * 70)
    
    # Generate decoys
    decoys = generate_decoys(incidents, CONFIG["target_decoys"])
    logger.info(f"Generated {len(decoys)} decoy documents")
    
    # The paired queries: every incident that has a leaky log beside its gated one.
    test_incidents = [inc for inc in incidents if inc["leaky_logs"]][:CONFIG["test_incidents"]]
    assert SMOKE_TEST or len(test_incidents) == 200, f"expected the 200 paired incidents, found {len(test_incidents)}"
    logger.info(f"Testing with {len(test_incidents)} incidents, {len(ARMS)} arms")

    results = {arm: {"noise_levels": {}, "test_count": len(test_incidents)} for arm in ARMS}
    
    for noise_count in CONFIG["noise_levels"]:
        logger.info(f"\n--- Noise Level: {noise_count} decoys ---")
        
        # Create fresh ChromaDB for each noise level
        client = chromadb.Client()
        collection = client.create_collection(
            name=f"noise_test_{noise_count}",
            metadata={"hnsw:space": "cosine"}
        )
        
        # Add real incidents
        for inc in incidents:
            doc_text = f"{inc.get('company', '')} {inc.get('category', '')} {inc.get('root_cause', '')}"
            embedding = get_embedding(ollama_client, doc_text)
            collection.add(
                ids=[inc["id"]],
                embeddings=[embedding],
                documents=[doc_text],
                metadatas=[{"root_cause": inc.get("root_cause", ""), "is_decoy": False}]
            )
        
        # Add decoys
        for i, decoy in enumerate(decoys[:noise_count]):
            embedding = get_embedding(ollama_client, decoy["content"][:1000])
            collection.add(
                ids=[f"decoy_{i}"],
                embeddings=[embedding],
                documents=[decoy["content"][:1000]],
                metadatas=[{"root_cause": "", "is_decoy": True}]
            )
        
        logger.info(f"Collection size: {collection.count()}")
        
        # Test retrieval accuracy, both arms against this one collection
        for arm, (query_field, _) in ARMS.items():
            hits = {}
            decoy_retrieved = 0

            for test in test_incidents:
                query_embedding = get_embedding(ollama_client, test[query_field][:1000])

                results_query = collection.query(
                    query_embeddings=[query_embedding],
                    n_results=5
                )

                top_ids = results_query["ids"][0] if results_query["ids"] else []
                top_metadatas = results_query["metadatas"][0] if results_query["metadatas"] else []

                # Is the incident's own document in the top 5?
                hits[test["id"]] = int(test["id"] in top_ids)

                # Count decoys in top-5
                decoy_retrieved += sum(1 for m in top_metadatas if m.get("is_decoy", False))

            accuracy = sum(hits.values()) / len(test_incidents)
            avg_decoys_in_top5 = decoy_retrieved / len(test_incidents)

            results[arm]["noise_levels"][str(noise_count)] = {
                "accuracy": round(accuracy, 4),
                "avg_decoys_in_top5": round(avg_decoys_in_top5, 2),
                "collection_size": collection.count(),
                "hits": hits,
            }

            logger.info(f"  {arm}: accuracy {accuracy*100:.1f}%, avg decoys in top-5: {avg_decoys_in_top5:.2f}")

    # Save results, one file per arm
    for arm, (_, name) in ARMS.items():
        output_file = CONFIG["results_dir"] / name
        with open(output_file, 'w') as f:
            json.dump(results[arm], f, indent=2)
        logger.info(f"Results ({arm}) saved to {output_file}")

    logger.info("\n✅ Noise test complete!")
    return results

# ============================================================================
# MAIN
# ============================================================================

def main():
    logger = setup_logging()
    
    logger.info("=" * 70)
    logger.info("LogChain Noise Sensitivity Test")
    logger.info("=" * 70)
    logger.info(f"Started: {datetime.now().isoformat()}")
    
    # Connect to Ollama
    import ollama
    ollama_client = ollama.Client(host=CONFIG["ollama_host"])
    
    try:
        ollama_client.list()
        logger.info("✓ Ollama connected")
    except Exception as e:
        logger.error(f"❌ Ollama connection failed: {e}")
        sys.exit(1)

    # Load data
    incidents = load_incidents(logger)
    if not incidents:
        logger.error("❌ No incidents found!")
        sys.exit(1)

    # Run test.  A failure ends the run with its traceback and a non-zero exit: nothing is written.
    run_noise_test(logger, ollama_client, incidents)


if __name__ == "__main__":
    main()
