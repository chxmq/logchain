#!/usr/bin/env python3
"""
Evidence audit on public data sets whose logs a language model wrote
from a known answer: SLS-Bench and CloudAnoBench.

For every item, E = leakage_ratio(documented cause, log text) from
tools/check_log_leakage.py (the fraction of the cause's content words that occur
in the logs), the banned-phrase check on the log text, and the share of items
at or above the gate (0.35).  The same quantities are computed for the leaky,
gated and real logs of this benchmark, and every group gets a shuffled-pairing
baseline: the logs of each item scored against the cause of ANOTHER item, over
1,000 shuffles (seed 42).  That baseline is what E would be with no dependence
on the item's own cause.

Documented cause
  SLS-Bench      the one-paragraph text under "### Summary" inside the
                 "## Primary diagnosis" section of the reference answer in
                 problems.jsonl (the incident models are in the authors' code
                 repository, not in the dataset repository read here).
  CloudAnoBench  the scenario name and one-line description in the data set's
                 README.md ("Scenario N: <name> - <description>"); scenario 17
                 of the anomaly set has no description and is left out.
Log text
  SLS-Bench      the `message` column of logs/<id>.csv (every row).  A second
                 column of the output uses only rows at WARN or above.
  CloudAnoBench  the whole <case>.log file.

Usage:
  python run_experiment.py --sls DIR_WITH_problems.jsonl_AND_logs.zip --cloud DIR_WITH_*_dataset_FOLDERS

Reads the downloads as text only (the zip is read member by member, nothing is
extracted).  Writes research/results/outside_datasets/{outside_datasets.json,
per_item_E.csv, ecdf.csv}.
"""

import argparse
import csv
import json
import re
import statistics
import sys
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tools"))
import check_log_leakage as audit  # noqa: E402

GATE = 0.35
SEED = 42
SHUFFLES = 1000
OUT = ROOT / "research" / "results" / "outside_datasets"
INCIDENTS = ROOT / "research" / "data" / "real_incidents"
WARN_LEVELS = {"WARN", "WARNING", "ERROR", "CRITICAL", "FATAL"}
SOURCES = {
    "sls_bench": {"name": "SLS-Bench", "repo": "dynatrace-oss/SLS-Bench",
                  "commit": "5faa2560af5522ea25502e9d86d7470c92c4c355", "licence": "CC BY 4.0"},
    "cloudanobench": {"name": "CloudAnoBench", "repo": "jayzou3773/CloudAnoBench",
                      "commit": "2bcf820c10ed135c989c98ca50800eed966a76f4", "licence": "CC BY 4.0"},
}
csv.field_size_limit(10**7)


def summarize(e, banned_items=None):
    e = list(e)
    out = {"n": len(e), "mean_E": statistics.mean(e), "median_E": statistics.median(e), "max_E": max(e),
           "n_at_or_above_gate": sum(x >= GATE for x in e), "share_at_or_above_gate": sum(x >= GATE for x in e) / len(e),
           "n_E_zero": sum(x == 0 for x in e)}
    if banned_items is not None:
        out["n_items_with_banned_phrase"] = sum(bool(b) for b in banned_items)
    return out


def derangement(rng, n):
    while True:
        p = rng.permutation(n)
        if not (p == np.arange(n)).any():
            return p


def shuffled(M):
    """Shuffled pairing.  M[i, j] = E of item i's logs against cause j (square
    matrix).  Each shuffle gives every item the cause of another item.  Returns the per-shuffle mean, median and
    share at or above the gate, and the per-item mean over shuffles."""
    rng = np.random.default_rng(SEED)
    n = len(M)
    means, medians, shares = [], [], []
    per_item = np.zeros(n)
    for _ in range(SHUFFLES):
        j = derangement(rng, n)
        e = M[np.arange(n), j]
        per_item += e
        means.append(e.mean()); medians.append(float(np.median(e))); shares.append((e >= GATE).mean())
    return means, medians, shares, per_item / SHUFFLES


def shuffled_summary(observed, means, medians, shares):
    q = lambda v: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]
    return {"shuffles": SHUFFLES, "seed": SEED,
            "mean_E": float(np.mean(means)), "mean_E_95": q(means),
            "median_E": float(np.mean(medians)), "share_at_or_above_gate": float(np.mean(shares)),
            "share_at_or_above_gate_95": q(shares),
            "p_shuffled_mean_at_least_observed": (1 + sum(m >= np.mean(observed) for m in means)) / (SHUFFLES + 1)}


def matrix(causes, texts):
    """Square or rectangular E matrix through the audit's own leakage_ratio."""
    return np.array([[audit.leakage_ratio(c, t) for c in causes] for t in texts])


def vocabulary_text(text):
    """The words leakage_ratio would extract from `text`, as a short text with the same result."""
    return " ".join(sorted(audit.content_words(text)))


def group_block(causes, texts):
    """E matrix of every item's logs against every cause, and its diagonal (the observed E)."""
    M = matrix(causes, [vocabulary_text(t) for t in texts])
    return M, np.diag(M)


# ----------------------------------------------------------------- our benchmark
def reference():
    arms = {"leaky": ([], [], []), "gated": ([], [], []), "real": ([], [], [])}
    for d in sorted(INCIDENTS.glob("incident_*")):
        gt = json.loads((d / "ground_truth.json").read_text())
        cause, real = gt["root_cause"], bool(gt.get("logs_available"))
        gated = (d / "logs.txt").read_text()
        if real:
            arms["real"][0].append((d.name, cause)); arms["real"][1].append(gated)
        elif (d / "logs_leaky.txt").exists():
            arms["gated"][0].append((d.name, cause)); arms["gated"][1].append(gated)
            arms["leaky"][0].append((d.name, cause)); arms["leaky"][1].append((d / "logs_leaky.txt").read_text())
    out, rows = {}, []
    for arm, (ic, texts, _) in arms.items():
        causes = [c for _, c in ic]
        M, obs = group_block(causes, texts)
        banned = [audit.banned_phrase_hits(t) for t in texts]
        means, medians, shares, per = shuffled(M)
        s = summarize(obs, banned)
        s["shuffled"] = shuffled_summary(obs, means, medians, shares)
        out[arm] = s
        for (i, _), e, es, b in zip(ic, obs, per, banned):
            rows.append({"dataset": "ours", "group": arm, "item": i, "E": round(float(e), 6),
                         "E_shuffled_mean": round(float(es), 6), "E_warn_and_above": "", "n_cause_words": "",
                         "banned_phrases": ";".join(b)})
    return out, rows


# ---------------------------------------------------------------- SLS-Bench
def sls_cause(answer):
    m = re.search(r"^## Primary diagnosis\s*$(.*?)(?=^## |\Z)", answer, re.M | re.S)
    s = re.search(r"^### Summary\s*$(.*?)(?=^#{2,3} |\Z)", m.group(1), re.M | re.S) if m else None
    if not s or not s.group(1).strip():
        raise SystemExit("no Primary diagnosis / Summary in a reference answer")
    return s.group(1).strip()


def sls(path):
    problems = [json.loads(l) for l in (path / "problems.jsonl").read_text().splitlines() if l.strip()]
    causes = {p["id"]: sls_cause(p["answer"]) for p in problems}
    ids = [p["id"] for p in problems]
    z = zipfile.ZipFile(path / "logs.zip")
    infos = {i.filename: i for i in z.infolist() if re.fullmatch(r"logs/[0-9a-f]{8}\.csv", i.filename)}
    if sum(i.file_size for i in infos.values()) > 2 * 10**9:
        raise SystemExit("zip larger than expected")
    texts, warn_texts, banned, info = [], [], [], {}
    for pid in ids:
        rows, uniq, uniq_warn = 0, set(), set()
        hits = {p: 0 for p in audit.BANNED_PHRASES}
        with z.open(infos[f"logs/{pid}.csv"]) as f:
            for r in csv.DictReader((l.decode("utf-8", "replace") for l in f), strict=False):
                rows += 1
                m = r["message"]
                low = m.lower()
                for p in hits:
                    if p in low:
                        hits[p] += 1
                uniq.add(m)
                if r["level"].upper() in WARN_LEVELS:
                    uniq_warn.add(m)
        texts.append("\n".join(uniq)); warn_texts.append("\n".join(uniq_warn))
        banned.append(audit.banned_phrase_hits(texts[-1]))
        info[pid] = {"rows": rows, "unique_messages": len(uniq), "warn_rows_unique": len(uniq_warn), "rows_with_phrase": hits}
    cl = [causes[i] for i in ids]
    results = {}
    for key, tx in (("all_rows", texts), ("warn_and_above", warn_texts)):
        # the full-text value of the first item is checked against the vocabulary shortcut
        assert abs(audit.leakage_ratio(cl[0], tx[0]) - audit.leakage_ratio(cl[0], vocabulary_text(tx[0]))) < 1e-12
        M, obs = group_block(cl, tx)
        means, medians, shares, per = shuffled(M)
        s = summarize(obs, banned if key == "all_rows" else None)
        s["shuffled"] = shuffled_summary(obs, means, medians, shares)
        results[key] = (s, obs, per)
    rows = []
    for k, pid in enumerate(ids):
        rows.append({"dataset": "sls_bench", "group": "all", "item": pid, "E": round(float(results["all_rows"][1][k]), 6),
                     "E_shuffled_mean": round(float(results["all_rows"][2][k]), 6),
                     "E_warn_and_above": round(float(results["warn_and_above"][1][k]), 6),
                     "n_cause_words": len(audit.content_words(cl[k])), "banned_phrases": ";".join(banned[k])})
    words = [len(audit.content_words(c)) for c in cl]
    phrase_items = {p: sum(info[i]["rows_with_phrase"][p] > 0 for i in ids) for p in audit.BANNED_PHRASES}
    phrase_rows = {p: sum(info[i]["rows_with_phrase"][p] for i in ids) for p in audit.BANNED_PHRASES}
    block = {"all_rows": results["all_rows"][0], "warn_and_above": results["warn_and_above"][0],
             "cause_content_words": {"min": min(words), "median": statistics.median(words), "max": max(words)},
             "log_rows": {"min": min(v["rows"] for v in info.values()), "median": statistics.median(v["rows"] for v in info.values()),
                          "max": max(v["rows"] for v in info.values()), "total": sum(v["rows"] for v in info.values())},
             "banned_phrase_items": phrase_items, "banned_phrase_rows": phrase_rows}
    return block, rows


# ------------------------------------------------------------- CloudAnoBench
def cloud(path):
    readme = (path / "README.md").read_text()
    sections = {"anom": "anomaly", "mali": "malicious", "norm": "normal"}
    # the README lists scenarios under three headings, in this order
    blocks = {}
    cur = None
    for line in readme.splitlines():
        if line.startswith("## "):
            cur = ("anom" if "Anomaly scenarios" in line else "mali" if "Malicious Events scenarios" in line
                   else "norm" if "Deceptive Normal" in line else None)
        m = re.match(r"- \*\*Scenario (\d+)\*\*: (.+)$", line)
        if m and cur:
            blocks[(cur, int(m.group(1)))] = m.group(2).strip()
    cases = []
    skipped = 0
    for kind, label in sections.items():
        for d in sorted((path / f"{kind}_dataset").glob("scenario_*")):
            k = (kind, int(d.name.split("_")[1]))
            for f in sorted(d.glob(f"{kind}_*.log")):
                cause = blocks.get(k, "")
                if cause.startswith("(Additional"):
                    skipped += 1
                    continue
                cases.append((label, k, f.stem, cause, f.read_text(errors="replace")))
    scen = sorted({c[1] for c in cases})
    sidx = {s: i for i, s in enumerate(scen)}
    scause = [blocks[s] for s in scen]
    texts = [vocabulary_text(c[4]) for c in cases]
    Ms = np.array([[audit.leakage_ratio(sc, t) for sc in scause] for t in texts])   # cases x scenarios
    own = np.array([sidx[c[1]] for c in cases])
    obs = Ms[np.arange(len(cases)), own]
    # shuffled pairing: each case against the cause of a case of ANOTHER scenario
    rng = np.random.default_rng(SEED)
    n = len(cases)
    means, medians, shares = [], [], []
    per = np.zeros(n)
    labels = np.array([c[0] for c in cases])
    by_label = {l: np.where(labels == l)[0] for l in sections.values()}
    stats = {}
    for _ in range(SHUFFLES):
        j = own[rng.integers(0, n, n)]
        bad = j == own
        while bad.any():
            j[bad] = own[rng.integers(0, n, bad.sum())]
            bad = j == own
        e = Ms[np.arange(n), j]
        per += e
        means.append(e.mean()); medians.append(float(np.median(e))); shares.append((e >= GATE).mean())
        for l, ix in by_label.items():
            stats.setdefault(l, ([], [], []))
            stats[l][0].append(e[ix].mean()); stats[l][1].append(float(np.median(e[ix]))); stats[l][2].append((e[ix] >= GATE).mean())
    per /= SHUFFLES
    banned = [audit.banned_phrase_hits(c[4]) for c in cases]
    out = {"cases_used": n, "cases_left_out_no_description": skipped,
           "cause_content_words": {"min": min(len(audit.content_words(c)) for c in scause),
                                   "median": statistics.median(len(audit.content_words(c)) for c in scause),
                                   "max": max(len(audit.content_words(c)) for c in scause)},
           "all": {**summarize(obs, banned), "shuffled": shuffled_summary(obs, means, medians, shares)},
           "banned_phrase_items": {p: sum(p in c[4].lower() for c in cases) for p in audit.BANNED_PHRASES}}
    for l, ix in by_label.items():
        s = summarize(obs[ix], [banned[i] for i in ix])
        s["scenarios"] = len({cases[i][1] for i in ix})
        s["shuffled"] = shuffled_summary(obs[ix], *stats[l])
        out[l] = s
    per_scenario = []
    for s in scen:
        ix = np.where(own == sidx[s])[0]
        per_scenario.append({"set": s[0], "scenario": s[1], "cause": blocks[s], "cause_content_words": len(audit.content_words(blocks[s])),
                             "cases": len(ix), "mean_E": float(obs[ix].mean()), "mean_E_shuffled": float(per[ix].mean())})
    out["per_scenario"] = per_scenario
    rows = [{"dataset": "cloudanobench", "group": c[0], "item": c[2], "E": round(float(obs[k]), 6),
             "E_shuffled_mean": round(float(per[k]), 6), "E_warn_and_above": "",
             "n_cause_words": len(audit.content_words(c[3])), "banned_phrases": ";".join(banned[k])}
            for k, c in enumerate(cases)]
    return out, rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sls", type=Path, required=True)
    ap.add_argument("--cloud", type=Path, required=True)
    a = ap.parse_args()
    ours, rows = reference()
    s_block, s_rows = sls(a.sls)
    c_block, c_rows = cloud(a.cloud)
    OUT.mkdir(parents=True, exist_ok=True)
    result = {"metadata": {"gate": GATE, "seed": SEED, "shuffles": SHUFFLES, "sources": SOURCES,
                           "E": "audit.leakage_ratio(documented cause, log text): share of the cause's content words (>=4 letters, stop list removed) present in the logs",
                           "banned_phrases": list(audit.BANNED_PHRASES)},
              "ours": ours, "sls_bench": s_block, "cloudanobench": c_block}
    (OUT / "outside_datasets.json").write_text(json.dumps(result, indent=2, default=lambda o: o.item()))
    allrows = rows + s_rows + c_rows
    with open(OUT / "per_item_E.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(allrows[0])); w.writeheader(); w.writerows(allrows)
    grid = np.round(np.arange(0, 1.0001, 0.01), 2)
    series = {}
    for r in allrows:
        series.setdefault(f"{r['dataset']}:{r['group']}:observed", []).append(float(r["E"]))
        series.setdefault(f"{r['dataset']}:{r['group']}:shuffled_mean_per_item", []).append(float(r["E_shuffled_mean"]))
    with open(OUT / "ecdf.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["E"] + list(series))
        for g in grid:
            w.writerow([g] + [round(float((np.array(v) <= g + 1e-9).mean()), 4) for v in series.values()])
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
