#!/usr/bin/env python3
"""
Repeated outages and weak causes in the benchmark, and the main result without them.

Two records with the same source address (an archived copy counts as the page itself) are one
outage, unless corpus_notes.json lists them as different events; the notes also hold the pairs
that describe one outage from two sources, the records whose documented cause names no cause or
stops inside a sentence, and the other known flaws.  These lists come from reading the records.
Another count compares the records with our
copy of the public list "A List of Post-mortems!" (sources/raw/github/incident_001.md): how many
synthetic records link to a report in it, and for how many at least half of the documented
cause stands in it word for word, in one run.  The main result (leaky against gated logs, and
same-generator against gated logs) is computed again on

  one_record_per_outage   the first record of every outage
  cause_names_a_cause     without the records whose cause names no cause
  no_known_flaw           one record per outage, and no record that the notes list with a flaw
  without_completed_pairs without the four leaky logs written later to complete the pairs
  first_prompt_only       only the leaky logs written from the whole summary (186)

Calls no model.  Writes results/corpus_checks/corpus_checks.json (RESULTS_DIR moves the folder).
Usage: python research/tools/corpus_checks.py [--self-check]
"""

import json
import os
import re
import sys
from pathlib import Path

import numpy as np

RESEARCH = Path(__file__).resolve().parents[1]
INCIDENTS = RESEARCH / "data" / "real_incidents"
RESULTS = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results"))
JUDGES = ("claude", "llama", "qwen")
BOOT, SEED = 10_000, 42


def address(source: str) -> str:
    source = re.sub(r"https?://web\.archive\.org/web/\d+[a-z_]*/", "", source or "")
    found = re.search(r"https?://[^\s\)\]]+", source)
    return re.sub(r"^https?://(www\.)?", "", found.group(0).lower()).rstrip("/") if found else ""


def repeated(source: dict, different: list, same: list) -> list:
    """Groups of records of one outage: by source address, without the pairs in `different`, joined by the pairs in `same`."""
    group = {}
    for i in sorted(source):
        group.setdefault(address(source[i]) or i, []).append(i)
    groups = [g for g in group.values() if g not in different] + [[i] for pair in different for i in pair]
    for a, b in same:
        ga, gb = (next(g for g in groups if x in g) for x in (a, b))
        if ga is not gb:
            groups.remove(gb)
            ga.extend(gb)
    return sorted(sorted(g) for g in groups if len(g) > 1)


def longest_run(cause: list, text: str) -> int:
    """Length of the longest run of the words in `cause` that stands in `text` (words joined by single spaces)."""
    best = 0
    for a in range(len(cause)):
        while a + best < len(cause) and f" {' '.join(cause[a:a + best + 1])} " in text:
            best += 1
    return best


def from_public_list(truth: dict, synthetic: list) -> dict:
    listed = (INCIDENTS / "sources" / "raw" / "github" / "incident_001.md").read_text()
    words = lambda t: re.findall(r"[a-z0-9]+", t.lower())
    links = {address(u) for u in re.findall(r"https?://[^)\s]+", listed)}
    text = " " + " ".join(words(re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", listed))) + " "
    linked = [i for i in synthetic if address(truth[i].get("source")) in links]
    quoted = [i for i in synthetic if 2 * longest_run(words(truth[i]["root_cause"]), text) >= len(words(truth[i]["root_cause"]))]
    assert set(quoted) <= set(linked)
    return {"linked": len(linked), "cause_quoted": len(quoted), "ids_with_quoted_cause": quoted}


def read_rows(rel: str) -> dict:
    return {r["id"]: r for r in (json.loads(l) for l in (RESULTS / rel).read_text().splitlines() if l.strip())}


def paired(a, b) -> dict:
    """Means of two arms on the same incidents, their ratio and difference, with percentile intervals."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    idx = np.random.default_rng(SEED).integers(0, len(a), (BOOT, len(a)))
    ci = lambda x: [round(float(v), 6) for v in np.percentile(x, [2.5, 97.5])]
    return {"mean": round(float(a.mean()), 6), "gated_mean": round(float(b.mean()), 6), "ratio": round(float(a.mean() / b.mean()), 6),
            "ratio_ci95": ci(a[idx].mean(1) / b[idx].mean(1)), "difference": round(float((a - b).mean()), 6), "difference_ci95": ci((a - b)[idx].mean(1))}


def self_check():
    s = {"a": "see https://www.x.org/1/", "b": "https://web.archive.org/web/2020id_/http://x.org/1", "c": "https://x.org/2", "d": "https://x.org/2", "e": ""}
    assert repeated(s, [], []) == [["a", "b"], ["c", "d"]] and repeated(s, [["c", "d"]], [["e", "b"]]) == [["a", "b", "e"]]
    assert longest_run("a b c d".split(), " x b c d y ") == 3 and longest_run(["a"], " b ") == 0
    p = paired([0.4] * 9, [0.1] * 9)
    assert p["ratio"] == 4 and p["difference_ci95"] == [0.3, 0.3]
    print("self-check passed")


def main():
    self_check()
    if "--self-check" in sys.argv:
        return
    notes = json.loads((INCIDENTS / "corpus_notes.json").read_text())
    truth = {d.name: json.loads((d / "ground_truth.json").read_text()) for d in sorted(INCIDENTS.glob("incident_*"))}
    synthetic = [i for i in truth if not truth[i].get("logs_available")]
    groups = repeated({i: truth[i].get("source") for i in truth}, notes["same_source_different_events"], notes["same_outage_different_source"])
    later = {i for g in groups for i in g[1:]}
    weak, cut, leaky = set(notes["cause_names_no_cause"]), set(notes["cause_stops_inside_a_sentence"]), notes["leaky_logs"]
    flawed = weak | cut | later | set(notes["not_a_software_outage"]) | set(notes["organization_wrong"]) | set(notes["impossible_dates"])
    assert weak | cut <= set(synthetic) and set(leaky["written_to_complete_the_pairs"]) <= set(leaky["written_with_the_first_500_characters"])
    sets = {"all": synthetic, "one_record_per_outage": [i for i in synthetic if i not in later],
            "cause_names_a_cause": [i for i in synthetic if i not in weak],
            "no_known_flaw": [i for i in synthetic if i not in flawed],
            "without_completed_pairs": [i for i in synthetic if i not in leaky["written_to_complete_the_pairs"]],
            "first_prompt_only": [i for i in synthetic if i not in leaky["written_with_the_first_500_characters"]]}
    out = {"records": len(truth), "repeated_outages": len(groups), "records_of_repeated_outages": sum(map(len, groups)), "groups": groups,
           "distinct_outages": len(truth) - len(later), "distinct_synthetic_outages": len(sets["one_record_per_outage"]),
           "public_list": from_public_list(truth, synthetic),
           "cause_names_no_cause": len(weak), "cause_stops_inside_a_sentence": len(cut),
           "sets": {name: {"n": len(ids)} for name, ids in sets.items()}}
    for j in JUDGES:
        s = read_rows(f"positive_control/multi_judge/judged_{j}.jsonl")
        for name, ids in sets.items():
            arm = {a: [s[i][a] for i in ids] for a in ("leaky", "same_generator", "gated")}
            out["sets"][name][j] = {a: paired(arm[a], arm["gated"]) for a in ("leaky", "same_generator")}
    # the benchmark's mean scores without the records whose cause names no cause
    scored = {j: read_rows(f"accuracy/judged_{j}.jsonl") for j in JUDGES}
    out["benchmark_mean_where_the_cause_names_a_cause"] = {"n": len(truth) - len(weak), **{
        j: round(float(np.mean([r["narrative"] for i, r in scored[j].items() if i not in weak])), 6) for j in JUDGES}}
    # retrieval: queries whose nearest other postmortem is another record of the same outage
    of = {i: n for n, g in enumerate(groups) for i in g}
    near = {i: r["neighbor_id"] for i, r in read_rows("baselines/rag.jsonl").items()}
    out["queries_answered_by_the_same_outage"] = sorted(i for i, k in near.items() if i in of and of[i] == of.get(k))
    path = RESULTS / "corpus_checks" / "corpus_checks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"{out['repeated_outages']} outages have {out['records_of_repeated_outages']} records; {out['distinct_outages']} distinct outages, "
          f"{out['distinct_synthetic_outages']} among the {len(synthetic)} synthetic records; {len(weak)} causes name no cause; "
          f"{len(out['queries_answered_by_the_same_outage'])} retrieval queries get their own outage back; "
          f"{out['public_list']['linked']} synthetic records link to a report in the public list and {out['public_list']['cause_quoted']} quote it")
    for name, v in out["sets"].items():
        print(f"{name:24s} n={v['n']:3d} " + " | ".join(f"{j} {v[j]['leaky']['ratio']:.2f}x {v[j]['leaky']['difference']:+.3f} {v[j]['leaky']['difference_ci95']} "
              f"same writer {v[j]['same_generator']['difference']:+.3f} {v[j]['same_generator']['difference_ci95']}" for j in JUDGES))


if __name__ == "__main__":
    main()
