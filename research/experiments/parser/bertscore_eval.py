#!/usr/bin/env python3
"""
Full-dataset BERTScore evaluation of the LLM parser's free-text fields.

Re-parses the full BGL and HDFS 2k sets with the production LogParser,
stores every (prediction, ground-truth) pair, and computes BERTScore F1 on
the free-text fields (message, component) over every entry the parser
produced, alongside exact-match on the same pairs.

The parser returns every entry with the number of the line it came from
(parse_indexed_async), so each entry is paired with its own input line and no
alignment rule is needed.  A line the parser returns no entry for yields no
pair.  A batch whose model call failed (timeout, disconnect) is not written:
the parser's deterministic handlers would have answered in the model's place;
the next run parses it again.  Each pair stores the parser's error text for
its line and whether the entry is the model's own (from_model) or was supplied
by the parser's regex fallback or deterministic backfill.  The report gives two
separate numbers and never combines them: coverage (the share of lines with
ground truth for which the model returned its own entry) and fidelity (BERTScore
F1 and exact match on those model-parsed entries only).

Ground-truth extraction is imported from run_experiment.py so the two
evaluations can never drift apart.

Usage:
  OLLAMA_HOST=... uv run --with ollama --with bert-score python bertscore_eval.py
  ... python bertscore_eval.py --report-only     (score the stored pairs; no model call)
  SMOKE_TEST=1 ... (32 lines per dataset)

Outputs (data/, or $RESULTS_DIR/parser/):
  parse_pairs_{BGL,HDFS}.jsonl   per-entry pairs (checkpointed, resumable)
  bertscore_report.json          aggregate report
"""

import asyncio
import importlib.util
import json
import os
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[2] / "app" / "backend"))
from app.log_parser import LogParser

# Import ground-truth extractors from the canonical experiment module.
spec = importlib.util.spec_from_file_location("exact_match", HERE / "run_experiment.py")
exact_match = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exact_match)

OUT_DIR = Path(os.environ["RESULTS_DIR"]) / "parser" if os.environ.get("RESULTS_DIR") else HERE / "data"
# A parser call the endpoint broke, as accuracy's parse_call_failures defines it.
CALL_FAILED = re.compile(r"LLM parse failed \((?!JSONDecodeError|ValueError)")
# Error text that says an entry is not the model's item: a fallback or the backfill supplied it.
NOT_MODEL = ("fallback", "omitted", "invalid LLM item")
DATASETS = {"BGL": exact_match.extract_ground_truth_bgl, "HDFS": exact_match.extract_ground_truth_hdfs}
MAX_SAMPLES = 32 if os.environ.get("SMOKE_TEST") else 2000
BATCH = 16


def parse_dataset(name: str, extract_gt, report_only: bool = False) -> tuple:
    """Return (pairs, lines_with_ground_truth)."""
    logs = exact_match.load_loghub_dataset(name, MAX_SAMPLES)
    if not logs:
        raise SystemExit(f"dataset {name} unavailable")
    eligible = sum(1 for l in logs if extract_gt(l["raw"]) is not None)

    pairs_file = OUT_DIR / f"parse_pairs_{name}.jsonl"
    if report_only:
        return [json.loads(l) for l in pairs_file.read_text().splitlines() if l.strip()], eligible
    done = set()
    if pairs_file.exists():
        for line in pairs_file.read_text().splitlines():
            try:
                done.add(json.loads(line)["idx"])
            except json.JSONDecodeError:
                continue
    if done:
        print(f"{name}: resuming, {len(done)} entries already parsed")

    parser = LogParser(model="llama3.2:3b", timeout=180)
    todo = [(i, l["raw"]) for i, l in enumerate(logs)
            if i not in done and extract_gt(l["raw"]) is not None]
    print(f"{name}: parsing {len(todo)} lines (of {len(logs)} loaded)")

    # One event loop for every batch: the parser keeps one async HTTP client, which cannot move to a new loop.
    loop = asyncio.new_event_loop()
    for start in range(0, len(todo), BATCH):
        chunk = todo[start:start + BATCH]
        try:
            outcome = loop.run_until_complete(parser.parse_indexed_async("\n".join(raw for _, raw in chunk)))
        except Exception as e:
            print(f"  batch at {start}: failed ({type(e).__name__}) — skipped")
            continue
        broken = [e for e in outcome.parse_errors if CALL_FAILED.search(e)]
        if broken:
            print(f"  batch at {start}: the model call failed, not written; run again to retry: {broken[0][:120]}")
            continue
        with open(pairs_file, "a") as fh:
            # line_no is the 1-based position of the entry's source line within this chunk
            for line_no, entry in outcome.indexed_entries:
                if not 1 <= line_no <= len(chunk):
                    continue
                idx, raw = chunk[line_no - 1]
                gt = extract_gt(raw)
                errors = [e for e in outcome.parse_errors if e.startswith((f"line {line_no}:", "batch"))]
                fh.write(json.dumps({
                    "idx": idx, "raw": raw,
                    "gt_message": gt["message"], "gt_component": gt["component"],
                    "pred_message": entry.message, "pred_component": entry.component,
                    "parse_errors": errors, "from_model": not any(k in e for e in errors for k in NOT_MODEL),
                }) + "\n")
        print(f"  {name}: {min(start + BATCH, len(todo))}/{len(todo)}, "
              f"{len(outcome.indexed_entries)} of {len(chunk)} lines returned an entry")

    loop.close()
    if not pairs_file.exists():
        print(f"{name}: WARNING — no batches succeeded, no pairs file")
        return [], eligible
    return [json.loads(l) for l in pairs_file.read_text().splitlines()], eligible


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report_only = "--report-only" in sys.argv
    parsed = {name: parse_dataset(name, gt_fn, report_only) for name, gt_fn in DATASETS.items()}
    all_pairs = {name: pairs for name, (pairs, _) in parsed.items()}
    eligible = {name: n for name, (_, n) in parsed.items()}

    from bert_score import score as bert_score
    report = {"coverage": {}, "fidelity": {}, "smoke_test": bool(os.environ.get("SMOKE_TEST"))}
    for name, pairs in all_pairs.items():
        own = [p for p in pairs if p.get("from_model", True)]
        # coverage: how many lines the model itself returned an entry for
        report["coverage"][name] = {
            "lines_with_ground_truth": eligible[name],
            "lines_parsed_by_model": len(own),
            "fraction": round(len(own) / eligible[name], 4) if eligible[name] else 0.0,
            "lines_supplied_by_fallback": len(pairs) - len(own),
            "lines_without_entry": eligible[name] - len(pairs)}
        # fidelity: the score on those model-parsed entries only
        report["fidelity"][name] = {}
        for field in ("message", "component"):
            usable = [(p[f"pred_{field}"] or "", p[f"gt_{field}"] or "") for p in own]
            usable = [(a, b) for a, b in usable if a.strip() and b.strip()]
            if not usable:
                continue
            cands, refs = zip(*usable)
            # Raw F1 is the headline; baseline-rescaled F1 is more discriminative. Report both.
            _, _, f1_raw = bert_score(list(cands), list(refs), lang="en",
                                      rescale_with_baseline=False, verbose=False)
            _, _, f1_rs = bert_score(list(cands), list(refs), lang="en",
                                     rescale_with_baseline=True, verbose=False)
            exact = statistics.mean(a.strip().lower() == b.strip().lower() for a, b in usable)
            report["fidelity"][name][field] = {
                "n": len(usable),
                "bertscore_f1_raw": round(float(f1_raw.mean()), 4),
                "bertscore_f1_rescaled": round(float(f1_rs.mean()), 4),
                "bertscore_f1_rescaled_p25": round(float(f1_rs.quantile(0.25)), 4),
                "exact_match": round(exact, 4),
            }
            print(f"{name}/{field}: n={len(usable)} F1raw={float(f1_raw.mean()):.4f} "
                  f"F1rescaled={float(f1_rs.mean()):.4f} exact={exact:.4f}")

    (OUT_DIR / "bertscore_report.json").write_text(json.dumps(report, indent=2))
    print(f"Written: {OUT_DIR / 'bertscore_report.json'}")


if __name__ == "__main__":
    main()
