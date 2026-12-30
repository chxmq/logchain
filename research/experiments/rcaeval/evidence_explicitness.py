#!/usr/bin/env python3
"""
Evidence explicitness (E) for the 360 log-bearing RCAEval cases.

The central claim is that measured RCA accuracy tracks how
explicitly the telemetry states the root cause (E).  On the synthetic
benchmark E is lexical: the fraction of ground-truth root-cause content words
present in the logs.  On RCAEval the ground truth is the faulty *service*, so
the analogous quantity is how explicitly the post-injection error telemetry
points at that service.  Two quantities, fixed before looking at their
relation to accuracy:

  E_svc   share of post-injection ERROR-level lines attributable to the
          ground-truth service (emitted by it, by one of its sidecars/dbs, or
          naming it in the message), minus the same share in the equal-length
          pre-injection window, clipped to [0, 1].  "How much of the new error
          evidence points at the answer."
  self    whether the ground-truth service itself emits ERROR-level lines at a
          higher rate after injection than before ("writes its cause into its
          own logs").

Windows, ERROR inference, and service matching are the ones
run_experiment.py uses.  Reads logs.csv straight from the Zenodo zips, so
the ~36 GB extraction is not needed.

Caveat: E_svc and the mention-attribution ranking both
count error lines that point at a service, so E_svc vs. mention accuracy is
partly definitional; the graph-structural variant (earliest root ERROR node)
is the less circular comparison, and the per-class separation of E itself does
not depend on either ranking.

Usage:  python evidence_explicitness.py              -> data/evidence_explicitness.json
        python evidence_explicitness.py --summarize  (re-derive statistics from the
                                                      stored per-case rows, no zips)
"""

import csv
import io
import json
import statistics
import sys
import zipfile
from collections import defaultdict
from pathlib import Path

from scipy.stats import kruskal, mannwhitneyu, spearmanr

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_experiment import CONFIG, DATA_DIR, FAULT_CLASS, OUT_DIR, infer_level, parse_fault_dir, service_hit


def case_evidence(fh, inject_ts: int, gt: str) -> dict:
    w = CONFIG["window_seconds"]
    counts = {"pre": defaultdict(int), "post": defaultdict(int)}
    for row in csv.DictReader(fh):
        try:
            ts_s = int(row["timestamp"]) / 1e9
        except (KeyError, ValueError, TypeError):
            continue
        if not (inject_ts - w <= ts_s <= inject_ts + w):
            continue
        if infer_level(row) not in {"ERROR", "CRITICAL", "FATAL"}:
            continue
        side = "pre" if ts_s < inject_ts else "post"
        comp = (row.get("container_name") or "unknown").strip()
        msg = (row.get("message") or "")[:500].lower()
        own = service_hit(comp, gt)
        counts[side]["errors"] += 1
        counts[side]["own"] += own
        counts[side]["attributed"] += own or gt.lower() in msg
    share = {s: (c["attributed"] / c["errors"] if c["errors"] else 0.0) for s, c in counts.items()}
    return {
        "E_svc": round(min(1.0, max(0.0, share["post"] - share["pre"])), 4),
        "self": counts["post"]["own"] > counts["pre"]["own"],
        "post_errors": counts["post"]["errors"],
        "pre_errors": counts["pre"]["errors"],
    }


def main():
    out_path = OUT_DIR / "evidence_explicitness.json"
    if "--summarize" in sys.argv:
        summarize(json.loads(out_path.read_text())["cases"], out_path)
        return
    scored = {json.loads(l)["case"]: json.loads(l)
              for l in (OUT_DIR / "checkpoint.jsonl").read_text().splitlines() if l.strip()}
    rows = []
    for zpath in sorted(DATA_DIR.glob("RE*.zip")):
        z = zipfile.ZipFile(zpath)
        names = set(z.namelist())
        for inj in sorted(n for n in names if n.endswith("inject_time.txt")):
            base = inj.rsplit("/", 1)[0]
            logs = base + "/logs.csv"
            if logs not in names:
                continue
            rel = f"{zpath.stem}/{base}"
            if rel not in scored:
                continue
            gt, fault = parse_fault_dir(base.split("/")[-2])
            inject_ts = int(z.read(inj).decode().strip())
            with z.open(logs) as raw:
                ev = case_evidence(io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=""),
                                   inject_ts, gt)
            rec = scored[rel]
            rows.append({"case": rel, "fault": fault, "class": FAULT_CLASS[fault], **ev,
                         "graph_avg5": statistics.mean(rec[f"graph_acc@{k}"] for k in range(1, 6)),
                         "mention_avg5": statistics.mean(rec[f"mention_acc@{k}"] for k in range(1, 6))})
            print(f"[{len(rows)}] {rel}: E_svc={ev['E_svc']} self={ev['self']} "
                  f"errors pre/post={ev['pre_errors']}/{ev['post_errors']}", flush=True)
    summarize(rows, out_path)


def summarize(rows: list, out_path: Path):
    by_class = defaultdict(list)
    for r in rows:
        by_class[r["class"]].append(r)
    summary = {
        c: {"n": len(rs),
            "E_svc_mean": round(statistics.mean(r["E_svc"] for r in rs), 4),
            "E_svc_median": round(statistics.median(r["E_svc"] for r in rs), 4),
            "self_emission_rate": round(statistics.mean(r["self"] for r in rs), 4),
            "graph_avg5": round(statistics.mean(r["graph_avg5"] for r in rs), 4),
            "mention_avg5": round(statistics.mean(r["mention_avg5"] for r in rs), 4)}
        for c, rs in sorted(by_class.items())
    }
    code = [r["E_svc"] for r in by_class["code"]]
    resource = [r["E_svc"] for r in by_class["cpu/mem/disk"]]
    tests = {
        "kruskal_E_svc_across_classes_p": kruskal(*[[r["E_svc"] for r in rs] for rs in by_class.values()]).pvalue,
        "mannwhitney_E_svc_code_vs_resource_p": mannwhitneyu(code, resource, alternative="two-sided").pvalue,
        "spearman_E_svc_vs_graph_avg5": dict(zip(("rho", "p"), spearmanr(
            [r["E_svc"] for r in rows], [r["graph_avg5"] for r in rows]))),
        "spearman_E_svc_vs_mention_avg5": dict(zip(("rho", "p"), spearmanr(
            [r["E_svc"] for r in rows], [r["mention_avg5"] for r in rows]))),
    }
    # a description, not a test: the same correlations inside each system (Online Boutique, Sock Shop, Train Ticket)
    of_system = lambda s: [r for r in rows if r["case"].split("/")[0].endswith("-" + s)]
    within = {s: {"n": len(of_system(s)), **{v: round(float(spearmanr([r["E_svc"] for r in of_system(s)], [r[f"{v}_avg5"] for r in of_system(s)])[0]), 4)
                                             for v in ("graph", "mention")}} for s in ("OB", "SS", "TT")}
    report = {"description": __doc__.strip().splitlines()[0], "n": len(rows),
              "window_seconds": CONFIG["window_seconds"], "by_class": summary,
              "fault_order_by_accuracy_matches_E": [c for c, _ in sorted(summary.items(), key=lambda kv: -kv[1]["E_svc_mean"])]
              == [c for c, _ in sorted(summary.items(), key=lambda kv: -kv[1]["graph_avg5"])],
              "tests": {k: (float(f"{v:.3g}") if isinstance(v, float) else
                            {kk: float(f"{float(vv):.3g}") for kk, vv in v.items()}) for k, v in tests.items()},
              "spearman_within_system": within,
              "cases": rows}
    out_path.write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))


if __name__ == "__main__":
    main()
