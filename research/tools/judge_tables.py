#!/usr/bin/env python3
"""
Judge one table of texts in one session, with one judge.

Every text of an incident is scored together, in a seeded random order, and the
incidents are visited in a seeded random order, so no arm of a comparison is
judged earlier or later than another.  The judge, its prompt and its score
parsing are accuracy's JudgeClient (run_multi_judge.make_judge), unchanged.

Tables (--table), with the texts each incident contributes:
  positive_control  200 synthetic incidents.  The pipeline narrative on the
                    leaky, gated and same-generator logs and the random line of
                    each; the highest-severity line and the top content words on
                    the leaky and gated logs; the zero-shot answers of Claude
                    and Llama-3.3-70B on the leaky and gated logs.  Experiments
                    1, 2, 3 and 5 all read this one file.
  accuracy          250 incidents: the pipeline narrative and its heuristic line.
  human_evaluation  50 incidents: the three texts the raters read, as printed in
                    rating_sheet.csv (their slots are named by answer_key.json),
                    against the cause that the raters' own sheets print.
  same_family       50 incidents: the narrative on the same-family logs and on
                    the gated logs.
  repeat            200 synthetic incidents: the gated narrative of two runs
                    under identical settings.
  cause_masking     200 synthetic incidents: the pipeline narrative and the
                    three line readers on the leaky logs with the cause's words
                    masked and with the lines holding them removed.

Judging needs RESULTS_DIR, the results folder of the run (research/results is the
committed one; --assemble reads it by default): predictions.jsonl of
experiments 1, 5 and 8 (tools/write_narratives.py), the answers of experiment 3,
the logs of experiment 5, the narratives of experiment 7.  A table is refused
while any text it needs is missing.  The rated texts of the human evaluation
are the ones on the rating sheets and are never regenerated.

Each row stores the order of judging and the model name every response
returned (judge_model).  A text the judge could not score stays empty and is
retried by the next run; scores already stored are kept.

Usage:
  python judge_tables.py --table positive_control --judge claude|qwen|llama [--shard K/N] [--items a,b]
  python judge_tables.py --table accuracy --assemble     # the three judges' scores in one file
  python judge_tables.py --self-check
ANTHROPIC_API_KEY, QWEN_HOST, LLAMA_HOST as in run_multi_judge.py; CLAUDE_MODEL overrides the Claude model id.
SMOKE_TEST=N judges the first N incidents of the table.
"""

import argparse
import csv
import importlib.util
import json
import os
import random
import statistics
import sys
from pathlib import Path

RESEARCH = Path(__file__).resolve().parents[1]
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
INCIDENT_DIR = RESEARCH / "data" / "real_incidents"
SEED = 42
MAX_UNSCORED_IN_A_ROW = 10                   # this many texts in a row without a score: the judge is unreachable
ARMS = ("leaky", "gated", "same_generator")
LARGER = ("claude", "llama70b")          # the systems of larger_readers
JUDGE_COLUMN = {"claude": "claude", "llama": "llama", "qwen": "qwen"}   # the column names of judgments.jsonl


def read_jsonl(path: Path) -> dict:
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def ground_truth(i: str) -> dict:
    return json.loads((INCIDENT_DIR / i / "ground_truth.json").read_text())


def incident_ids(synthetic_only: bool = False) -> list:
    ids = sorted(d.name for d in INCIDENT_DIR.glob("incident_*"))
    return [i for i in ids if not ground_truth(i).get("logs_available")] if synthetic_only else ids


def simple_readers():
    """The three line extractors of simple_readers, loaded by path (its file name is not unique)."""
    if "simple_readers" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "simple_readers", RESEARCH / "experiments" / "simple_readers" / "run_experiment.py")
        sys.modules["simple_readers"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules["simple_readers"])
    return sys.modules["simple_readers"].SYSTEM_FN


# ---------------------------------------------------------------- tables ---
# Each returns {item: lambda incident id -> text}.  A lambda raises KeyError or
# FileNotFoundError when its text does not exist yet.
def positive_control() -> dict:
    pred = {"leaky": read_jsonl(RESULTS / "positive_control" / "predictions.jsonl"),
            "gated": read_jsonl(RESULTS / "accuracy" / "predictions.jsonl"),
            "same_generator": read_jsonl(RESULTS / "same_generator" / "predictions.jsonl")}
    logs = {"leaky": lambda i: (INCIDENT_DIR / i / "logs_leaky.txt").read_text(),
            "gated": lambda i: (INCIDENT_DIR / i / "logs.txt").read_text(),
            "same_generator": lambda i: (RESULTS / "same_generator" / "logs" / f"{i}.txt").read_text()}
    answers = {s: read_jsonl(RESULTS / "larger_readers" / f"checkpoint_{s}.jsonl") for s in LARGER}
    reader = simple_readers()
    items = {arm: lambda i, a=arm: pred[a][i]["narrative"] for arm in ARMS}
    items.update({f"random_{arm}": lambda i, a=arm: reader["random"](logs[a](i), i) for arm in ARMS})
    for arm in ("leaky", "gated"):
        for name in ("severity", "content"):
            items[f"{name}_{arm}"] = lambda i, a=arm, n=name: reader[n](logs[a](i), i)
        for s in LARGER:
            items[f"{s}_{arm}"] = lambda i, a=arm, s=s: answers[s][i][f"{a}_pred"]
    return items


def accuracy() -> dict:
    pred = read_jsonl(RESULTS / "accuracy" / "predictions.jsonl")
    return {"narrative": lambda i: pred[i]["narrative"], "line": lambda i: pred[i]["line"]}


def human_evaluation() -> dict:
    """The three texts of each rated incident, as the raters read them (rating_sheet.csv, slots named by answer_key.json)."""
    folder = RESEARCH / "experiments" / "human_evaluation"
    key = json.loads((folder / "answer_key.json").read_text())["incidents"]
    with open(folder / "rating_sheet.csv", newline="") as fh:
        sheet = {r["incident_id"]: r for r in csv.DictReader(fh)}
    shown = {i: {cond: sheet[i][f"prediction_{slot}"] for slot, cond in key[i].items()} for i in key}
    return {c: lambda i, c=c: shown[i][c] for c in ("zero_shot", "baseline", "rag")}


def rated_causes() -> dict:
    """{incident: its cause as the raters read it}.  Four differ from ground_truth.json: two records were
    replaced after the texts were made (002, 012), and two causes are cut off in the sheets (072, 089)."""
    causes = []
    for path in sorted((RESEARCH / "experiments" / "human_evaluation").glob("rating_sheet_rater_*.csv")):
        with open(path, newline="") as fh:
            causes.append({r["incident_id"]: r["ground_truth"] for r in csv.DictReader(fh)})
    assert causes and all(c == causes[0] for c in causes), "the raters' sheets print different causes"
    return causes[0]


def same_family() -> dict:
    same = read_jsonl(RESULTS / "same_family" / "narratives.jsonl")
    gated = read_jsonl(RESULTS / "accuracy" / "predictions.jsonl")
    return {"same_family": lambda i: same[i]["narrative"], "cross_family": lambda i: gated[i]["narrative"]}


def repeat() -> dict:
    first = read_jsonl(RESULTS / "accuracy" / "predictions.jsonl")
    second = read_jsonl(RESULTS / "accuracy" / "predictions_repeat.jsonl")
    return {"gated": lambda i: first[i]["narrative"], "repeat": lambda i: second[i]["narrative"]}


def cause_masking() -> dict:
    """The pipeline and the three line readers on the two masked versions of the leaky logs."""
    folder = RESULTS / "cause_masking"
    reader = simple_readers()
    items = {}
    for kind in ("words", "lines"):
        pred = read_jsonl(folder / f"predictions_masked_{kind}.jsonl")
        logs = read_jsonl(folder / f"logs_masked_{kind}.jsonl")
        items[f"pipeline_masked_{kind}"] = lambda i, p=pred: p[i]["narrative"]
        for name in ("random", "severity", "content"):
            items[f"{name}_masked_{kind}"] = lambda i, l=logs, n=name: reader[n](l[i]["logs"], i)
    return items


def rated_ids() -> list:
    key = RESEARCH / "experiments" / "human_evaluation" / "answer_key.json"
    return sorted(json.loads(key.read_text())["incidents"])


# table: (texts, incidents, output file for a judge)
TABLES = {
    "positive_control": (positive_control, lambda: incident_ids(synthetic_only=True),
                         lambda j: RESULTS / "positive_control" / "multi_judge" / f"judged_{j}.jsonl"),
    "accuracy": (accuracy, incident_ids, lambda j: RESULTS / "accuracy" / f"judged_{j}.jsonl"),
    "human_evaluation": (human_evaluation, rated_ids,
                         lambda j: RESULTS / "human_evaluation" / f"judged_{j}.jsonl"),
    # the first 50 synthetic incidents, as same_family lists them
    "same_family": (same_family, lambda: incident_ids(synthetic_only=True)[:50], lambda j: RESULTS / "same_family" / f"judged_{j}.jsonl"),
    "repeat": (repeat, lambda: incident_ids(synthetic_only=True),
               lambda j: RESULTS / "accuracy" / f"repeat_judged_{j}.jsonl"),
    "cause_masking": (cause_masking, lambda: incident_ids(synthetic_only=True),
                      lambda j: RESULTS / "cause_masking" / f"judged_{j}.jsonl"),
}


# --------------------------------------------------------------- judging ---
def collect(items: dict, ids: list) -> dict:
    """{incident: {item: text}}; stops when a text the table needs does not exist."""
    texts, missing = {}, []
    for i in ids:
        texts[i] = {}
        for item, get in items.items():
            try:
                texts[i][item] = get(i)
            except (KeyError, FileNotFoundError):
                missing.append(f"{i}/{item}")
    if missing:
        raise SystemExit(f"{len(missing)} texts are missing under {RESULTS}, for example {missing[:5]}; "
                         f"generate them first")
    return texts


def judge_rows(judge, texts: dict, out: Path, shard: str = "0/1", log=print, causes: dict = None) -> int:
    """Score every text; return how many are still unscored.  Resumable: stored scores are kept.
    causes: {incident: cause to compare with}; ground_truth.json when not given."""
    done = read_jsonl(out)
    order = sorted(texts)
    random.Random(SEED).shuffle(order)
    k, n = map(int, shard.split("/"))
    order = [i for pos, i in enumerate(order) if pos % n == k]
    unscored = streak = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a") as fh:
        for pos, i in enumerate(order, 1):
            rec = dict(done.get(i) or {"id": i})
            todo = [item for item in texts[i] if rec.get(item) is None]
            if not todo:
                continue
            random.Random(f"{SEED}-{i}").shuffle(todo)
            truth = causes[i] if causes else ground_truth(i)["root_cause"]
            models = set(filter(None, str(rec.get("judge_model") or "").split("|")))
            judged = []
            for item in todo:
                judge.last_model = None
                rec[item] = judge.score(texts[i][item], truth)
                judged.append(item)
                if judge.last_model:
                    models.add(str(judge.last_model))
                    rec["judge_fingerprint"] = judge.last_fingerprint
                streak = 0 if rec[item] is not None else streak + 1
                if streak >= MAX_UNSCORED_IN_A_ROW:
                    break
            rec["order"] = rec.get("order", []) + judged
            rec["judge_model"] = "|".join(sorted(models)) or None
            unscored += sum(rec.get(item) is None for item in todo)
            if any(rec.get(item) is not None for item in texts[i]):     # a row without a single score is not written
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
            if streak >= MAX_UNSCORED_IN_A_ROW:
                # Stop instead of walking the whole table against a judge that does not answer.
                raise SystemExit(f"{judge.judge_name} left {streak} texts in a row unscored (last: {i}). "
                                 f"Is its endpoint up?  Run the same command again to resume.")
            log(f"[{pos}/{len(order)}] {judge.judge_name} {i}: "
                + " ".join(f"{item}={rec.get(item)}" for item in texts[i]), flush=True)
    return unscored


# ------------------------------------------------------ accuracy summary ---
def assemble_accuracy():
    """judgments.jsonl and condition_c2.json: one row per incident, the narrative score of each judge."""
    sys.path.insert(0, str(RESEARCH / "tools"))
    from check_log_leakage import leakage_ratio
    folder = RESULTS / "accuracy"
    pred = read_jsonl(folder / "predictions.jsonl")
    judged = {col: read_jsonl(folder / f"judged_{j}.jsonl") for j, col in JUDGE_COLUMN.items()}
    rows = []
    for i in incident_ids():
        gt = ground_truth(i)
        scores = {col: judged[col].get(i, {}).get("narrative") for col in judged}
        if i not in pred or None in scores.values():
            raise SystemExit(f"{i}: a prediction or a judge's narrative score is missing under {folder}")
        rows.append({"id": i, "logs_available": bool(gt.get("logs_available")), **scores,
                     "E": round(leakage_ratio(gt.get("root_cause", ""), (INCIDENT_DIR / i / "logs.txt").read_text()), 3)})
    summary = {"source": "accuracy, one judging session per judge", "n": len(rows)}
    for col in judged:
        mean = lambda rs: round(statistics.mean(r[col] for r in rs), 4)
        summary[col] = {"mean": mean(rows), "acc@0.7": round(sum(r[col] >= 0.7 for r in rows) / len(rows), 4),
                        "real_mean": mean([r for r in rows if r["logs_available"]]),
                        "synth_mean": mean([r for r in rows if not r["logs_available"]]), "n": len(rows)}
    with open(folder / "judgments.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps({k: r[k] for k in ("id", "logs_available", *judged)}) + "\n")
    per_incident = [{k: r[k] for k in ("id", "E", *judged, "logs_available")} for r in rows]
    (folder / "condition_c2.json").write_text(json.dumps({"summary": summary, "per_incident": per_incident}, indent=1))
    print(json.dumps(summary, indent=2))
    print(f"wrote {folder / 'judgments.jsonl'} and {folder / 'condition_c2.json'}")


def self_check():
    """The judging loop against a judge that fails every fourth call: order, resume, model string."""
    import tempfile

    class Stub:
        judge_name, calls, last_model, last_fingerprint = "stub", 0, None, None

        def score(self, text, truth):
            self.calls += 1
            if self.calls % 4 == 0:
                return None
            self.last_model = "stub-model-1"
            return round(len(text) / 100, 2)

    ids = incident_ids()[:6]
    texts = {i: {"a": "x" * 10, "b": "y" * 20, "c": "z" * 30} for i in ids}
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "judged_stub.jsonl"
        quiet = lambda *a, **k: None
        left = judge_rows(Stub(), texts, out, log=quiet)
        assert left == 4, left                                   # 18 calls, every fourth unscored
        left = judge_rows(Stub(), texts, out, log=quiet)         # second run: only the 4 gaps, one fails again
        rows = read_jsonl(out)
        assert left == 1 and len(rows) == 6
        assert sum(r[item] is not None for r in rows.values() for item in "abc") == 17
        assert all(set(r["order"]) == {"a", "b", "c"} and r["judge_model"] == "stub-model-1" for r in rows.values())
        assert {tuple(r["order"][:3]) for r in rows.values()} != {("a", "b", "c")}      # the order is shuffled
        assert judge_rows(Stub(), texts, Path(tmp) / "shard.jsonl", shard="1/3", log=quiet) == 1
        assert len(read_jsonl(Path(tmp) / "shard.jsonl")) == 2

        class Down(Stub):
            def score(self, text, truth):
                return None

        try:                                                     # a judge that never answers stops the run
            judge_rows(Down(), texts, Path(tmp) / "down.jsonl", log=quiet)
            raise AssertionError("a judge that never answers must stop the run")
        except SystemExit:
            assert not read_jsonl(Path(tmp) / "down.jsonl")       # and writes no row
        class Echo(Stub):                                        # the cause that is given is the one the judge sees
            def score(self, text, truth):
                return 1.0 if truth == "given" else 0.0

        judge_rows(Echo(), texts, Path(tmp) / "causes.jsonl", log=quiet, causes={i: "given" for i in ids})
        assert all(r[item] == 1 for r in read_jsonl(Path(tmp) / "causes.jsonl").values() for item in "abc")
    differs = {i for i, c in rated_causes().items() if c.strip() != ground_truth(i)["root_cause"].strip()}
    assert set(rated_causes()) == set(rated_ids()) and differs == {f"incident_{n}" for n in ("002", "012", "072", "089")}, differs
    assert len(incident_ids()) == 250 and len(incident_ids(synthetic_only=True)) == 200 and len(rated_ids()) == 50
    print("self-check passed")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--table", choices=list(TABLES))
    ap.add_argument("--judge", choices=list(JUDGE_COLUMN))
    ap.add_argument("--shard", default="0/1", help="K/N: every N-th incident of the seeded order, starting at K")
    ap.add_argument("--items", help="comma-separated subset of the table's texts (default: all)")
    ap.add_argument("--assemble", action="store_true", help="accuracy only: write judgments.jsonl and condition_c2.json")
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args(argv)
    if args.self_check:
        return self_check()
    if args.assemble:
        return assemble_accuracy()
    if not os.environ.get("RESULTS_DIR"):
        raise SystemExit("set RESULTS_DIR to the results folder of this run; judging writes into no results folder by default")
    if not (args.table and args.judge):
        ap.error("--table and --judge are required")

    build, ids, out = TABLES[args.table]
    items = build()
    if args.items:
        unknown = set(args.items.split(",")) - set(items)
        if unknown:
            ap.error(f"unknown items {sorted(unknown)}; the table has {sorted(items)}")
        items = {k: v for k, v in items.items() if k in args.items.split(",")}
    ids = ids()
    if os.environ.get("SMOKE_TEST"):
        ids = ids[:int(os.environ["SMOKE_TEST"])]
    texts = collect(items, ids)

    sys.path.insert(0, str(RESEARCH / "experiments" / "positive_control"))
    from run_multi_judge import make_judge
    judge = make_judge(args.judge)
    print(f"{args.table}, judge {args.judge} ({judge.judge_config['model']}), shard {args.shard}: "
          f"{len(texts)} incidents x {len(items)} texts -> {out(args.judge)}", flush=True)
    causes = rated_causes() if args.table == "human_evaluation" else None
    unscored = judge_rows(judge, texts, out(args.judge), args.shard, causes=causes)
    models = {r.get("judge_model") for r in read_jsonl(out(args.judge)).values()}
    print(f"done; models returned: {sorted(map(str, models))}; unscored texts: {unscored}")
    if unscored:
        sys.exit(f"{unscored} texts unscored: run the same command again")


if __name__ == "__main__":
    main()
