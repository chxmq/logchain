#!/usr/bin/env python3
"""
Mine Wikimedia's public incident documentation for reports with REAL log excerpts.

Wikitech (wikitech.wikimedia.org) hosts ~600 engineer-written incident reports
(Category:Incident documentation, 2011-present). Unlike corporate status pages,
these sometimes paste raw server logs, SAL entries, stack traces, or terminal
output. This miner is the wikitech counterpart of mine_real_logs.py and reuses
its logginess scoring:

  1. lists all category members via the MediaWiki API,
  2. fetches raw wikitext in batches of 50,
  3. extracts <pre>/<syntaxhighlight>/<source> blocks plus leading-space
     preformatted runs and scores them for log-like lines,
  4. writes candidates sorted by score for HUMAN verification --- nothing
     enters the benchmark without manual annotation.

Usage:
  uv run --with requests python research/tools/miners/mine_wikitech_logs.py

Output: research/tools/reports/wikitech_log_candidates.jsonl
        research/tools/reports/wikitech_log_candidates_review.md
"""

import json
import re
import time
from pathlib import Path

import requests

API = "https://wikitech.wikimedia.org/w/api.php"
UA = {"User-Agent": "LogChain-ResearchCollector/2.0 (+https://github.com/KTS-o7/graph-rca)"}
OUT_JSONL = Path(__file__).parent.parent / "reports" / "wikitech_log_candidates.jsonl"
OUT_MD = Path(__file__).parent.parent / "reports" / "wikitech_log_candidates_review.md"

# Same heuristics as mine_real_logs.py
TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}|\b\d{2}:\d{2}:\d{2}[.,]\d+|\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}")
LEVEL_RE = re.compile(r"\b(INFO|WARN(ING)?|ERROR|FATAL|CRITICAL|DEBUG|PANIC|TRACE)\b")
SHELL_RE = re.compile(r"^\s*[$#>]\s+\w|kubectl |systemctl |journalctl |Traceback \(most recent|panic:|goroutine \d+", re.MULTILINE)

BLOCK_RE = re.compile(
    r"<pre[^>]*>(.*?)</pre>|<syntaxhighlight[^>]*>(.*?)</syntaxhighlight>|<source[^>]*>(.*?)</source>",
    re.S | re.I,
)


def logginess(text: str) -> int:
    lines = [l for l in text.splitlines() if l.strip()]
    return sum(1 for l in lines
               if TS_RE.search(l) or LEVEL_RE.search(l) or SHELL_RE.search(l))


def list_incident_pages() -> list:
    titles, cont = [], {}
    while True:
        params = {"action": "query", "list": "categorymembers",
                  "cmtitle": "Category:Incident documentation",
                  "cmlimit": "500", "format": "json", **cont}
        r = requests.get(API, params=params, headers=UA, timeout=30).json()
        titles += [m["title"] for m in r["query"]["categorymembers"]
                   if m["ns"] == 0]
        if "continue" not in r:
            return titles
        cont = r["continue"]
        time.sleep(1)


def preformatted_runs(wikitext: str) -> list:
    """Wikitext lines starting with a space render preformatted; logs are
    often pasted that way. Collect runs of 3+ such lines."""
    runs, cur = [], []
    for line in wikitext.splitlines():
        if line.startswith(" ") and line.strip():
            cur.append(line[1:])
        else:
            if len(cur) >= 3:
                runs.append("\n".join(cur))
            cur = []
    if len(cur) >= 3:
        runs.append("\n".join(cur))
    return runs


def assess(title: str, wikitext: str) -> dict | None:
    blocks = ["".join(g) for g in BLOCK_RE.findall(wikitext)]
    blocks += preformatted_runs(wikitext)
    best_block, best_score, total = "", 0, 0
    for text in blocks:
        if len(text) < 80:
            continue
        s = logginess(text)
        total += s
        if s > best_score:
            best_score, best_block = s, text
    if total < 4:
        return None
    return {"title": title,
            "url": "https://wikitech.wikimedia.org/wiki/" + title.replace(" ", "_"),
            "log_lines_total": total, "best_block_score": best_score,
            "n_blocks": len(blocks), "sample": best_block[:600]}


def main():
    titles = list_incident_pages()
    print(f"category members: {len(titles)} pages")
    candidates, scanned = [], 0
    for i in range(0, len(titles), 50):
        batch = titles[i:i + 50]
        r = requests.get(API, params={
            "action": "query", "prop": "revisions", "rvprop": "content",
            "rvslots": "main", "format": "json",
            "titles": "|".join(batch)}, headers=UA, timeout=60).json()
        for page in r["query"]["pages"].values():
            scanned += 1
            revs = page.get("revisions")
            if not revs:
                continue
            wikitext = revs[0]["slots"]["main"].get("*", "")
            hit = assess(page["title"], wikitext)
            if hit:
                candidates.append(hit)
        print(f"  scanned {scanned}/{len(titles)}, log-bearing so far: {len(candidates)}")
        time.sleep(1.5)

    candidates.sort(key=lambda c: -c["log_lines_total"])
    with open(OUT_JSONL, "w") as f:
        for c in candidates:
            f.write(json.dumps(c) + "\n")

    with open(OUT_MD, "w") as f:
        f.write("# Wikitech incident-report log candidates\n\n")
        f.write(f"{len(candidates)} of {len(titles)} incident reports contain "
                "log-like content (same detector as real_log_candidates_review.md). "
                "Verify each page contains GENUINE incident telemetry (not config "
                "snippets, remediation commands, or the root-cause diff itself -- "
                "the latter would reintroduce answer leakage), then create "
                "`incident_2XX` entries.\n\n")
        f.write("| # | Score | Report | Verdict |\n|---|---|---|---|\n")
        for i, c in enumerate(candidates, 1):
            f.write(f"| {i} | {c['log_lines_total']} | [{c['title']}]({c['url']}) | |\n")
        f.write("\n## Captured samples\n\n")
        for i, c in enumerate(candidates, 1):
            f.write(f"### {i}. {c['title']} ({c['log_lines_total']} log-like lines)\n"
                    f"{c['url']}\n\n```\n{c['sample']}\n```\n\n")
    print(f"\nwrote {len(candidates)} candidates -> {OUT_JSONL.name}, {OUT_MD.name}")


if __name__ == "__main__":
    main()
