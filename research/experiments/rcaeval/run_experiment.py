#!/usr/bin/env python3
"""
A ranking built on LogChain's correlation graph, on RCAEval (real telemetry).

RCAEval (Pham et al., ASE'24/WWW'25; https://github.com/phamquiluan/RCAEval)
provides failure cases captured from real running microservice systems
(Online Boutique, Sock Shop, Train Ticket) with injected faults.  Each case
contains real logs (logs.csv), the fault injection timestamp, and the ground
truth root-cause service encoded in the directory name
({service}_{fault}/{instance}).

What this evaluates: the correlation graph (GraphGenerator) with a ranking
rule of this script, which turns the choice of one root line into a ranked list
of suspect services.  The rows carry no trace, request or group identifier, so
the graph links lines of one container only.  No LLM is involved: parsing quality is evaluated in
parser and narrative generation in accuracy and baselines; this
experiment isolates the
structural attribution logic on REAL logs with objective exact-match
scoring, immune to LLM-judge circularity.

Ranking rule (a direct generalization of app.graph_generator.find_root_cause):
services are ordered by (1) owning the earliest in-degree-zero ERROR-level
node in the correlation graph, (2) earliest ERROR timestamp, (3) ERROR
volume.  Ties broken by symptom-line volume.

Metric: Accuracy@k (k=1..5) and Avg@5 = mean(Acc@1..Acc@5), the metric used
by RCAEval's published baselines, computed overall, per system, per fault and
per fault class.

Chance reference: every case stores each variant's FULL ranking, that is the
candidate list the variant chooses from.  The chance row scores the same
candidates in random order: the probability that a uniformly random order puts
a matching container among the first k, 1 - C(n-g, k) / C(n, k) for n candidates
of which g match.  It is exact (no sampling) and is reported beside each variant.

The logs are read straight from the Zenodo zips in research/data/rcaeval/
(no extraction needed).

Usage:
  python run_experiment.py                  # every RE* zip
  python run_experiment.py --dataset RE2-SS
  python run_experiment.py --from-checkpoint   # re-score the stored rankings, no zips
  SMOKE_TEST=1 python run_experiment.py     # 3 cases
(RESULTS_DIR moves the results folder to $RESULTS_DIR/rcaeval/)
"""

import argparse
import csv
import io
import json
import os
import re
import statistics
import sys
import zipfile
from collections import defaultdict
from math import comb
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app" / "backend"))
from app.models import LogEntry, LogChain
from app.graph_generator import GraphGenerator

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "rcaeval"
OUT_DIR = (Path(os.environ["RESULTS_DIR"]) / "rcaeval" if os.environ.get("RESULTS_DIR")
           else Path(__file__).parent / "data")
csv.field_size_limit(sys.maxsize)

FAULT_CLASS = {"f1": "code", "f2": "code", "f3": "code", "f4": "code", "f5": "code",
               "loss": "packet loss", "socket": "socket/delay", "delay": "socket/delay",
               "cpu": "cpu/mem/disk", "mem": "cpu/mem/disk", "disk": "cpu/mem/disk"}

CONFIG = {
    # Anomalous window after fault injection (RCAEval injects at t and
    # records the anomalous period afterwards).
    "window_seconds": 600,
    # Real logs are dominated by INFO noise; keep severity lines plus
    # INFO lines that carry symptom vocabulary (a slow-query INFO line is
    # evidence).  Cap per case to bound memory.
    "max_lines_per_case": 8000,
}

SEVERITY_RE = re.compile(r'\b(ERROR|CRITICAL|FATAL|SEVERE)\b|"s":\s*"E"', re.IGNORECASE)
WARN_RE = re.compile(r'\bWARN(ING)?\b|"s":\s*"W"', re.IGNORECASE)
SYMPTOM_RE = re.compile(
    r"slow|timeout|timed out|retry|refused|fail|error|exception|unavailable|"
    r"denied|reset|dropped|congestion|saturat|latency|5\d\d\b",
    re.IGNORECASE,
)


def infer_level(row: dict) -> str:
    explicit = (row.get("level") or "").strip().upper()
    if explicit in {"ERROR", "CRITICAL", "FATAL", "WARN", "WARNING", "INFO", "DEBUG"}:
        return "WARNING" if explicit == "WARN" else explicit
    text = row.get("message") or ""
    if (row.get("error") or "").strip() or SEVERITY_RE.search(text):
        return "ERROR"
    if WARN_RE.search(text):
        return "WARNING"
    return "INFO"


def load_case_entries(inject_ts: int, fh) -> tuple:
    """Returns (post_entries, pre_symptom_rows, post_symptom_rows).

    post_entries feed the correlation graph (variant A).  The pre/post
    symptom rows — raw (component, lowercased message) pairs from equal
    windows before and after injection — feed the mention-differential
    ranking (variant B)."""
    w = CONFIG["window_seconds"]
    entries, pre_rows, post_rows = [], [], []
    for row in csv.DictReader(fh):
        try:
            ts_s = int(row["timestamp"]) / 1e9
        except (KeyError, ValueError, TypeError):
            continue
        if not (inject_ts - w <= ts_s <= inject_ts + w):
            continue
        message = (row.get("message") or "")[:500]
        component = (row.get("container_name") or "unknown").strip()
        level = infer_level(row)
        symptomatic = level != "INFO" or SYMPTOM_RE.search(message)
        if symptomatic:
            (pre_rows if ts_s < inject_ts else post_rows).append((component, message.lower()))
        if ts_s >= inject_ts and symptomatic and len(entries) < CONFIG["max_lines_per_case"]:
            entries.append(LogEntry(
                timestamp=datetime.fromtimestamp(ts_s, tz=timezone.utc),
                message=message,
                level=level,
                component=component,
            ))
    return entries, pre_rows, post_rows


def rank_by_mention_diff(pre_rows: list, post_rows: list) -> list:
    """Variant B: rank services by the INCREASE in symptomatic evidence
    pointing at them after injection, relative to the pre-fault baseline.
    Evidence for service S = symptom lines emitted by S itself, plus
    symptom lines from other services whose message names S (a caller
    logging 'payment timeout' blames payment, not itself)."""
    components = {c for c, _ in pre_rows} | {c for c, _ in post_rows}
    names = sorted(components, key=len, reverse=True)

    def evidence(rows):
        score = defaultdict(float)
        for src, msg in rows:
            score[src] += 1.0
            for svc in names:
                if svc != src and svc in msg:
                    score[svc] += 2.0  # being named in another's symptom line is stronger evidence
        return score

    pre, post = evidence(pre_rows), evidence(post_rows)
    diff = {svc: post.get(svc, 0.0) - pre.get(svc, 0.0) for svc in sorted(components)}   # sorted: ties break alphabetically, not by hash order
    return [svc for svc, _ in sorted(diff.items(), key=lambda kv: -kv[1])]


def rank_services(entries: list) -> list:
    """Build the correlation graph and rank components as root-cause
    suspects using the graph structure (see module docstring)."""
    if not entries:
        return []
    dag = GraphGenerator(LogChain(log_chain=entries)).generate_dag(analyse_root=False)
    root_ids = set(dag.root_ids)
    nodes_by_id = {n.id: n for n in dag.nodes}

    stats = defaultdict(lambda: {"root_err_ts": None, "first_err_ts": None,
                                 "errors": 0, "lines": 0})
    for node in dag.nodes:
        e = node.log_entry
        s = stats[e.component]
        s["lines"] += 1
        if e.level.upper() in {"ERROR", "CRITICAL", "FATAL", "SEVERE"}:
            s["errors"] += 1
            ts = e.timestamp.timestamp()
            if s["first_err_ts"] is None or ts < s["first_err_ts"]:
                s["first_err_ts"] = ts
            if node.id in root_ids and (s["root_err_ts"] is None or ts < s["root_err_ts"]):
                s["root_err_ts"] = ts

    INF = float("inf")
    ranked = sorted(
        stats.items(),
        key=lambda kv: (
            kv[1]["root_err_ts"] if kv[1]["root_err_ts"] is not None else INF,
            kv[1]["first_err_ts"] if kv[1]["first_err_ts"] is not None else INF,
            -kv[1]["errors"],
            -kv[1]["lines"],
        ),
    )
    return [name for name, _ in ranked]


def service_hit(ranked_component: str, gt_service: str) -> bool:
    """A ranked container counts as the ground-truth service if it is that
    service or one of its sidecars/databases (e.g. carts-db -> carts)."""
    c = ranked_component.lower()
    g = gt_service.lower()
    return c == g or c.startswith(g + "-") or c.startswith(g + "_")


def strict_hit(ranked_component: str, gt_service: str) -> bool:
    """Sensitivity variant: exact container-name match only (no sidecars)."""
    return ranked_component.lower() == gt_service.lower()


# Fault directories are {service}_{fault}, optionally with an injection-variant
# suffix (RE3-TT ships ts-route-service_f3_1).  A plain rsplit("_", 1) turns
# that into service "ts-route-service_f3" / fault "1", which can never match.
FAULT_DIR_RE = re.compile(
    r"^(?P<service>.+?)_(?P<fault>cpu|mem|disk|delay|loss|socket|f\d)(?:_\d+)?$")


def parse_fault_dir(name: str) -> tuple:
    m = FAULT_DIR_RE.match(name)
    if not m:
        raise ValueError(f"unrecognized fault directory: {name}")
    return m["service"], m["fault"]


def chance_acc(ranking: list, gt_service: str, k: int, hit=service_hit) -> float:
    """P(a uniformly random order of these candidates has a match in its first k)."""
    n = len(ranking)
    g = sum(hit(c, gt_service) for c in ranking)
    k = min(k, n)
    return 1.0 - comb(n - g, k) / comb(n, k) if n else 0.0


def score_rankings(rec: dict, gt_service: str) -> dict:
    """(Re)derive accuracy flags from the stored rankings, so a label
    correction never requires re-running the ranking over raw telemetry."""
    for variant in ("graph", "mention"):
        ranking = rec[f"rank_{variant}"]
        rec[f"n_candidates_{variant}"] = len(ranking)
        for k in range(1, 6):
            rec[f"{variant}_acc@{k}"] = any(service_hit(c, gt_service) for c in ranking[:k])
            rec[f"{variant}_strict_acc@{k}"] = any(strict_hit(c, gt_service) for c in ranking[:k])
            rec[f"{variant}_chance_acc@{k}"] = chance_acc(ranking, gt_service, k)
            rec[f"{variant}_chance_strict_acc@{k}"] = chance_acc(ranking, gt_service, k, strict_hit)
    return rec


def evaluate_case(rel: str, inject_ts: int, fh, gt_service: str) -> dict:
    entries, pre_rows, post_rows = load_case_entries(inject_ts, fh)
    rec = {
        "case": rel,
        "gt_service": gt_service,
        "n_entries": len(entries),
    }
    for variant, ranking in (("graph", rank_services(entries)),
                             ("mention", rank_by_mention_diff(pre_rows, post_rows))):
        rec[f"rank_{variant}"] = ranking
    return score_rankings(rec, gt_service)


def zip_cases(only: str = None):
    """Yield (zip path, member names, rel, directory in the zip, gt service, fault) per log-bearing case."""
    for zpath in sorted(DATA_DIR.glob("RE*.zip")):
        if only and zpath.stem != only:
            continue
        names = set(zipfile.ZipFile(zpath).namelist())
        for inj in sorted(n for n in names if n.endswith("inject_time.txt")):
            base = inj.rsplit("/", 1)[0]
            if base + "/logs.csv" in names and base.rsplit("/", 1)[1].isdigit():   # RE2-OB also holds a copy of one run
                gt_service, fault = parse_fault_dir(base.split("/")[-2])
                yield zpath, base, f"{zpath.stem}/{base}", gt_service, fault


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=None, help="e.g. RE2-SS (default: every RE* zip)")
    parser.add_argument("--from-checkpoint", action="store_true",
                        help="re-derive labels and re-score the checkpointed rankings, without the zips")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    checkpoint = OUT_DIR / "checkpoint.jsonl"
    done = {}
    if checkpoint.exists():
        for line in checkpoint.read_text().splitlines():
            try:
                rec = json.loads(line)
                if "rank_graph" in rec:       # a row without the full candidate lists is run again
                    done[rec["case"]] = rec
            except json.JSONDecodeError:
                continue

    cases = []     # (zip path or None, directory in the zip, rel, gt service, fault, system)
    if args.from_checkpoint:
        for rel in sorted(done):
            gt_service, fault = parse_fault_dir(Path(rel).parent.name)
            cases.append((None, None, rel, gt_service, fault, rel.split("/")[0]))
    else:
        for zpath, base, rel, gt_service, fault in zip_cases(args.dataset):
            cases.append((zpath, base, rel, gt_service, fault, zpath.stem))

    if os.environ.get("SMOKE_TEST"):
        cases = cases[:3]
        print(f"SMOKE TEST: {len(cases)} cases")
    print(f"Evaluating {len(cases)} cases ({len(done)} stored)")

    results = []
    zips = {}
    for i, (zpath, base, rel, gt, fault, system) in enumerate(cases, 1):
        if rel in done:
            rec = score_rankings(done[rel], gt)
        else:
            try:
                z = zips.setdefault(zpath, zipfile.ZipFile(zpath))
                inject_ts = int(z.read(base + "/inject_time.txt").decode().strip())
                with z.open(base + "/logs.csv") as raw:
                    rec = evaluate_case(rel, inject_ts,
                                        io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=""), gt)
            except Exception as e:
                print(f"[{i}/{len(cases)}] {rel}: FAILED {type(e).__name__}: {e}")
                continue
            rec.update(fault=fault, system=system)
            with open(checkpoint, "a") as fh:
                fh.write(json.dumps(rec) + "\n")
        rec.update(gt_service=gt, fault=fault, system=system, **{"class": FAULT_CLASS[fault]})
        results.append(rec)
        print(f"[{i}/{len(cases)}] {rel}: gt={gt} graph@5={rec['graph_acc@5']} mention@5={rec['mention_acc@5']} "
              f"(n={rec['n_entries']}, candidates {rec['n_candidates_graph']}/{rec['n_candidates_mention']})", flush=True)

    if not os.environ.get("SMOKE_TEST"):
        # Persist the corrected labels/flags so the checkpoint and the report agree.
        # Cases this run did not cover (another --dataset) are kept as they were.
        ran = {rec["case"] for rec in results}
        with open(checkpoint, "w") as fh:
            for rec in [r for case, r in done.items() if case not in ran] + results:
                fh.write(json.dumps(rec) + "\n")

    def agg(rows, variant, prefix=""):
        """Accuracy of the variant (prefix "") or of the same candidates in random order (prefix "chance_")."""
        out = {f"acc@{k}": round(statistics.mean(r[f"{variant}_{prefix}acc@{k}"] for r in rows), 6) for k in range(1, 6)}
        out["avg@5"] = round(statistics.mean(out[f"acc@{k}"] for k in range(1, 6)), 6)
        strict = [statistics.mean(r[f"{variant}_{prefix}strict_acc@{k}"] for r in rows) for k in range(1, 6)]
        out["strict_acc@5"] = round(strict[-1], 6)
        out["strict_avg@5"] = round(statistics.mean(strict), 6)
        out["n"] = len(rows)
        return out

    report = {"config": {**CONFIG, "run_date": datetime.now().isoformat(),
                         "matching": "acc/avg: container is the GT service or its sidecar/db "
                                     "(carts-db -> carts); strict_*: exact container name",
                         "chance": "the same candidates in random order, exact expectation",
                         "variants": {"graph": "graph-aware severity ranking (GraphGenerator roots)",
                                      "mention": "pre/post symptomatic-mention differential"}}}
    for variant in ("graph", "mention"):
        block = {"overall": agg(results, variant), "overall_chance": agg(results, variant, "chance_"),
                 "median_candidates": statistics.median(r[f"n_candidates_{variant}"] for r in results),
                 "ground_truth_among_candidates": round(statistics.mean(
                     any(service_hit(c, r["gt_service"]) for c in r[f"rank_{variant}"]) for r in results), 4),
                 "by_system": {}, "by_fault": {}, "by_class": {}}
        for key, field in (("by_system", "system"), ("by_fault", "fault"), ("by_class", "class")):
            groups = defaultdict(list)
            for r in results:
                groups[r.get(field, "?")].append(r)
            block[key] = {g: {**agg(rows, variant), "chance": agg(rows, variant, "chance_")}
                          for g, rows in sorted(groups.items())}
        report[variant] = block

    (OUT_DIR / "rcaeval_results.json").write_text(json.dumps(report, indent=2))
    for variant in ("graph", "mention"):
        print(f"\n{variant.upper()} overall: {report[variant]['overall']}")
        for fault, m in report[variant]["by_fault"].items():
            print(f"  {fault}: avg@5={m['avg@5']} (chance {m['chance']['avg@5']}) acc@1={m['acc@1']} (n={m['n']})")
    print(f"Written: {OUT_DIR / 'rcaeval_results.json'}")


if __name__ == "__main__":
    main()
