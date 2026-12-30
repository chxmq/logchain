#!/usr/bin/env python3
"""
End-to-end latency profiling.
Measures time spent in each component (LLM parsing, RAG retrieval, DAG
construction) with the production backend components.  Parsing is timed for one
line (parse_log) and for a batch of 16 real HDFS lines, the batch size the
system uses (parse_indexed_async), reported per line.

Usage:  OLLAMA_HOST=... python latency_profiling.py     (RESULTS_DIR moves the output to
        $RESULTS_DIR/parser/latency_breakdown.json)
"""

import asyncio
import platform
import time
import json
import statistics
import os
import sys
from datetime import datetime
from pathlib import Path

# The retrieval timing uses a knowledge base of its own, removed at the end.  Set before the
# backend import: app.config reads CHROMADB_PATH once, when it is first imported.
EXP_CHROMA_DIR = Path(__file__).parent / "data" / "chroma_db_latency"
os.environ["CHROMADB_PATH"] = str(EXP_CHROMA_DIR.absolute())

# --- Backend Integration ---
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app" / "backend"))
try:
    from app.log_parser import LogParser
    from app.database import VectorDatabaseHandler
    from app.models import LogEntry, LogChain
    from app.graph_generator import GraphGenerator
except ImportError as e:
    print(f"Error importing backend modules: {e}")
    sys.exit(1)
# ---------------------------

# Setup Env
if 'SSL_CERT_FILE' in os.environ:
    del os.environ['SSL_CERT_FILE']

SAMPLE_LOGS = [
    "2024-01-15T10:23:45.123Z ERROR [payment-service] Transaction failed: timeout connecting to payment gateway",
    "2024-01-15T10:23:46.456Z WARN [database-primary] High query latency detected: 2500ms for SELECT on orders table",
    "2024-01-15T10:23:47.789Z ERROR [api-gateway] Request timeout for /api/checkout - latency exceeded 5000ms threshold",
]

def measure_llm_parsing(log_entry: str) -> float:
    """Measure LogParser latency"""
    parser = LogParser(model="llama3.2:3b")
    start = time.perf_counter()
    try:
        parser.parse_log(log_entry)
        elapsed = time.perf_counter() - start
        return elapsed
    except (ValueError, RuntimeError) as e:   # what parse_log raises for a line it cannot parse; a bug must stop the run
        print(f"LLM Error: {e}")
        return time.perf_counter() - start

def measure_batch_parsing(lines: list) -> float:
    """Seconds for one batch of lines through the production batched parser."""
    parser = LogParser(model="llama3.2:3b", batch_size=len(lines), timeout=300)
    loop = asyncio.new_event_loop()
    start = time.perf_counter()
    try:
        outcome = loop.run_until_complete(parser.parse_indexed_async("\n".join(lines)))
    finally:
        loop.close()
    elapsed = time.perf_counter() - start
    if any("LLM parse failed" in e for e in outcome.parse_errors):   # a failed call is not a latency
        raise SystemExit(f"the batch call failed: {outcome.parse_errors[0][:150]}")
    return elapsed


def measure_dag_construction(log_entries: list) -> float:
    """Measure GraphGenerator latency"""
    # Create chain manually to isolate graph gen time
    entries = []
    for i, txt in enumerate(log_entries):
        entries.append(LogEntry(
            timestamp=f"2024-01-01T10:00:0{i}Z", message=txt, level="INFO",
            pid="", component="", error_code="", username="", ip_address="", group="", trace_id="", request_id=""
        ))
    chain = LogChain(log_chain=entries)
    
    start = time.perf_counter()
    try:
        gen = GraphGenerator(chain)
        gen.generate_dag()
        elapsed = time.perf_counter() - start
        return elapsed
    except Exception as e:
        print(f"DAG Error: {e}")
        return time.perf_counter() - start

def measure_rag_retrieval(query: str) -> float:
    """Measure VectorDB search latency"""
    fresh = not EXP_CHROMA_DIR.exists()     # before the handler creates the folder
    vdb = VectorDatabaseHandler()

    # Ensure there's at least one doc so search works
    if fresh:
        vdb.ef(["warmup"])  # warmup
        vdb.add_documents(["test doc"], [[0.1]*768])

    # Embed the query, then search by vector.  Asking the collection to embed the query itself
    # attaches a second embedding function, which current ChromaDB refuses (see
    # baselines/run_conditions.py).  An error stops the run: a failed search is not 0 ms.
    start = time.perf_counter()
    vdb._get_write_collection().query(query_embeddings=vdb.ef([query]), n_results=1)
    return time.perf_counter() - start

def run_profiling(num_runs: int = 5):
    if os.environ.get("SMOKE_TEST"):
        print("🔥 SMOKE TEST MODE ENABLED: 1 run only")
        num_runs = 1
    print("=" * 60)
    print("End-to-End Latency Profiling Experiment")
    print("=" * 60)
    
    hdfs = Path(__file__).resolve().parents[2] / "data" / "loghub" / "HDFS" / "HDFS_2k.log"
    batch_lines = hdfs.read_text().splitlines()[:16]
    llm_latencies = []
    batch_latencies = []       # seconds per line, a batch of 16 divided by 16
    dag_latencies = []
    rag_latencies = []
    
    print("Warming up...")
    measure_llm_parsing(SAMPLE_LOGS[0])
    measure_batch_parsing(batch_lines)

    for run in range(num_runs):
        print(f"Run {run + 1}/{num_runs}...")
        
        # 1. Parsing
        t = measure_llm_parsing(SAMPLE_LOGS[0])
        llm_latencies.append(t * 1000)
        print(f"  LLM: {t*1000:.0f}ms")
        
        t = measure_batch_parsing(batch_lines)
        batch_latencies.append(t * 1000 / len(batch_lines))
        print(f"  LLM batch of {len(batch_lines)}: {t*1000/len(batch_lines):.0f}ms per line")

        # 2. DAG
        t = measure_dag_construction(SAMPLE_LOGS)
        dag_latencies.append(t * 1000)
        print(f"  DAG: {t*1000:.1f}ms")
        
        # 3. RAG
        t = measure_rag_retrieval("payment failure")
        rag_latencies.append(t * 1000)
        print(f"  RAG: {t*1000:.0f}ms")

    # Stats
    llm_mean = statistics.mean(llm_latencies)
    dag_mean = statistics.mean(dag_latencies)
    rag_mean = statistics.mean(rag_latencies)
    total_mean = llm_mean + dag_mean + rag_mean
    
    results = {
        "experiment": "latency_profiling",
        "timestamp": datetime.now().isoformat(),
        "hardware": f"{platform.platform()}, {platform.machine()}, model llama3.2:3b via {os.environ.get('OLLAMA_HOST', 'default host')}",
        "runs": num_runs,
        "latency_ms": {
            "llm_parsing": {"mean": round(llm_mean, 1)},
            "llm_parsing_per_line_in_batch_of_16": {"mean": round(statistics.mean(batch_latencies), 1)},
            "dag_construction": {"mean": round(dag_mean, 1)},
            "rag_retrieval": {"mean": round(rag_mean, 1)},
            "total": {"mean": round(total_mean, 1)}
        },
        "breakdown_percentage": {
            "llm_parsing": round(llm_mean / total_mean * 100, 1),
            "rag_retrieval": round(rag_mean / total_mean * 100, 1),
            "dag_construction": round(dag_mean / total_mean * 100, 1),
        }
    }
    
    return results

def main():
    results = run_profiling(num_runs=3)
    
    print("\n" + "=" * 60)
    print("RESULTS")
    print("=" * 60)
    
    print("\nLatency Breakdown (ms):")
    for component in ["llm_parsing", "llm_parsing_per_line_in_batch_of_16", "dag_construction", "rag_retrieval"]:
        stats = results["latency_ms"][component]
        print(f"  {component}: {stats['mean']:.1f}ms")
    print(f"  TOTAL: {results['latency_ms']['total']['mean']:.1f}ms")
    
    output_path = (Path(os.environ["RESULTS_DIR"]) / "parser" if os.environ.get("RESULTS_DIR")
                   else Path(__file__).parent / "data") / "latency_breakdown.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, 'w') as f:
        json.dump(results, f, indent=2)
    print(f"\nResults saved to: {output_path}")

    # cleanup
    import shutil
    if EXP_CHROMA_DIR.exists():
        shutil.rmtree(EXP_CHROMA_DIR)

if __name__ == "__main__":
    main()
