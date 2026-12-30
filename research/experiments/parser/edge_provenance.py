#!/usr/bin/env python3
"""
Which correlation key builds each edge of the 250-incident benchmark's chains?

The chain builder links an entry to its most recent predecessor sharing a
trace_id / request_id, and falls back to component / group (30 s window) only
when the entry carries neither identifier.  Component is the parser's weakest
field on LogHub, so this reports, over every incident's actual parse:

  - edges built on an identifier vs. on the component/group fallback
  - entries that carry an identifier at all
  - in-domain component accuracy: the synthetic logs follow the fixed format
    "TIMESTAMP [LEVEL] service-name: message trace_id=...", so the true
    component of each such line is readable without a model.  Parsed entries
    carry no source line number, so each is aligned to the raw lines with the
    same timestamp (to the second) and counts as correct when its component
    equals one of those lines' service names (exact, case-insensitive)

Uses the production LogParser (llama3.2:3b) and GraphGenerator, unchanged.
Checkpointed per incident; resumable.  An incident whose row is an error is
parsed again by the next run; the last row of an incident counts.

Usage:  OLLAMA_HOST=http://localhost:11434 python edge_provenance.py [--shard K/N]
        -> results/parser/edge_provenance.json (RESULTS_DIR moves the results folder)
        --shard K/N parses only every N-th incident starting at K (run N copies
        in parallel against one server); --summarize only aggregates.
"""

import json
import os
import re
from collections import defaultdict
from datetime import timezone
import statistics
import sys
from pathlib import Path

RESEARCH = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RESEARCH.parent / "app" / "backend"))
sys.path.insert(0, str(RESEARCH / "tools"))
from app.graph_generator import GraphGenerator  # noqa: E402
from app.log_parser import LogParser  # noqa: E402
from fix_log_artifacts import TS_RE, parse_ts  # noqa: E402

INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
OUT = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results")) / "parser"
LINE_RE = re.compile(r"^\S+\s+\[(?:INFO|WARN|WARNING|ERROR|CRITICAL|DEBUG)\]\s+([\w.-]+):", re.I)


def second_key(ts) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def incident_stats(logs: str) -> dict:
    chain = LogParser(model="llama3.2:3b", timeout=180).parse_log(logs)
    dag = GraphGenerator(chain).generate_dag(analyse_root=False)
    id_edges = fallback_edges = with_id = 0
    for node in dag.nodes:
        e = node.log_entry
        has_id = bool(e.trace_id or e.request_id)
        with_id += has_id
        if has_id:
            id_edges += len(node.parent_ids)
        else:
            fallback_edges += len(node.parent_ids)
    # In-domain component accuracy, aligned by timestamp.
    truth = defaultdict(set)
    structured = 0
    for line in logs.splitlines():
        m, t = LINE_RE.match(line.strip()), TS_RE.match(line.strip())
        ts = parse_ts(t.group(1)) if t else None
        if m and ts:
            structured += 1
            truth[second_key(ts)].add(m.group(1).lower())
    comp_total = comp_hit = 0
    for e in chain.log_chain:
        services = truth.get(second_key(e.timestamp))
        if services:
            comp_total += 1
            comp_hit += (e.component or "").strip().lower() in services
    return {"entries": len(dag.nodes), "entries_with_id": with_id,
            "id_edges": id_edges, "fallback_edges": fallback_edges,
            "component_checked": comp_total, "component_exact": comp_hit,
            "structured_lines": structured, "total_lines": len(logs.splitlines()),
            "parse_error_text": list(chain.parse_errors)}


def main():
    shard = next((a.split("=", 1)[1] if "=" in a else sys.argv[sys.argv.index(a) + 1]
                  for a in sys.argv if a.startswith("--shard")), "0/1")
    k, n = map(int, shard.split("/"))
    summarize_only = "--summarize" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    ckpt = OUT / "edge_provenance_checkpoint.jsonl"
    done = {}
    if ckpt.exists():
        done = {r["id"]: r for r in (json.loads(l) for l in ckpt.read_text().splitlines() if l.strip())}
    with open(ckpt, "a") as fh:
        for idx, d in enumerate(sorted(INCIDENT_DIR.glob("incident_*"))):
            if summarize_only or (d.name in done and "error" not in done[d.name]) or idx % n != k:
                continue
            gt = json.loads((d / "ground_truth.json").read_text())
            try:
                rec = {"id": d.name, "real": bool(gt.get("logs_available")),
                       **incident_stats((d / "logs.txt").read_text())}
            except Exception as ex:
                rec = {"id": d.name, "error": f"{type(ex).__name__}: {ex}"}
            done[d.name] = rec
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            print(json.dumps(rec), flush=True)

    rows = [r for r in done.values() if "error" not in r]
    summary = {"n_incidents": len(rows), "errors": [r["id"] for r in done.values() if "error" in r]}
    for label, keep in (("all", lambda r: True), ("synthetic", lambda r: not r["real"]),
                        ("real", lambda r: r["real"])):
        sub = [r for r in rows if keep(r)]
        if not sub:
            continue
        edges = sum(r["id_edges"] + r["fallback_edges"] for r in sub)
        summary[label] = {
            "n": len(sub),
            "edges": edges,
            "fallback_edge_share": round(sum(r["fallback_edges"] for r in sub) / edges, 4) if edges else None,
            "entries_with_id_share": round(sum(r["entries_with_id"] for r in sub) / sum(r["entries"] for r in sub), 4),
            "incidents_with_any_fallback_edge": sum(r["fallback_edges"] > 0 for r in sub),
            "component_exact_match": (round(sum(r["component_exact"] for r in sub)
                                            / sum(r["component_checked"] for r in sub), 4)
                                      if sum(r["component_checked"] for r in sub) else None),
            "component_checked": sum(r["component_checked"] for r in sub),
        }
    (OUT / "edge_provenance.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
