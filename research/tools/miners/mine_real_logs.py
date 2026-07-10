#!/usr/bin/env python3
"""
Mine public postmortem sources for incidents that include REAL log excerpts.

The benchmark currently has only 4 real-log incidents (the natural rate in
corporate status-page postmortems). Engineering-blog postmortems embed
actual terminal output far more often. This miner:

  1. collects candidate URLs from the same source families used to build
     the original benchmark (danluu/post-mortems) plus the Kubernetes
     Failure Stories list (k8s.af),
  2. fetches each page politely and extracts <pre>/<code> blocks,
  3. scores each block for "logginess" (timestamps, level tokens, shell
     prompts, stack traces) and shortlists pages with substantial real
     log content,
  4. writes candidates.jsonl sorted by score for HUMAN verification ---
     nothing enters the benchmark without manual annotation.

Usage:
  uv run --with requests --with beautifulsoup4 python research/tools/miners/mine_real_logs.py
  SMOKE_TEST=1 ... (first 25 URLs)

Output: research/tools/reports/real_log_candidates.jsonl + summary on stdout.
"""

import json
import os
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

OUT = Path(__file__).parent.parent / "reports" / "real_log_candidates.jsonl"
UA = {"User-Agent": "LogChain-ResearchCollector/2.0 (+https://github.com/KTS-o7/graph-rca)"}

SOURCE_LISTS = [
    ("danluu", "https://raw.githubusercontent.com/danluu/post-mortems/master/README.md"),
    ("k8s-failure-stories", "https://codeberg.org/hjacobs/kubernetes-failure-stories/raw/branch/main/README.md"),
]

TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}|\b\d{2}:\d{2}:\d{2}[.,]\d+|\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}")
LEVEL_RE = re.compile(r"\b(INFO|WARN(ING)?|ERROR|FATAL|CRITICAL|DEBUG|PANIC|TRACE)\b")
SHELL_RE = re.compile(r"^\s*[$#>]\s+\w|kubectl |systemctl |journalctl |Traceback \(most recent|panic:|goroutine \d+", re.MULTILINE)


def collect_urls() -> list:
    urls = []
    for source, list_url in SOURCE_LISTS:
        try:
            md = requests.get(list_url, headers=UA, timeout=20).text
        except Exception as e:
            print(f"source {source} failed: {e}")
            continue
        found = re.findall(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", md)
        for title, url in found:
            if any(skip in url for skip in ("github.com/danluu", "github.com/hjacobs",
                                            "twitter.com", "youtube.com", "youtu.be",
                                            "slideshare", "speakerdeck", ".pdf")):
                continue
            urls.append({"source": source, "title": title.strip(), "url": url})
        print(f"{source}: {len(found)} links, kept {len(urls)} cumulative")
    seen, unique = set(), []
    for u in urls:
        if u["url"] not in seen:
            seen.add(u["url"])
            unique.append(u)
    return unique


def logginess(text: str) -> int:
    """Count log-like lines in a code block."""
    lines = [l for l in text.splitlines() if l.strip()]
    return sum(1 for l in lines
               if TS_RE.search(l) or LEVEL_RE.search(l) or SHELL_RE.search(l))


def assess(url: str) -> dict | None:
    try:
        r = requests.get(url, headers=UA, timeout=15)
        if r.status_code != 200 or len(r.content) > 3_000_000:
            return None
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception:
        return None
    best_block, best_score, total = "", 0, 0
    for block in soup.find_all(["pre", "code"]):
        text = block.get_text()
        if len(text) < 80:
            continue
        s = logginess(text)
        total += s
        if s > best_score:
            best_score, best_block = s, text
    if total < 4:
        # Fallback for pages without extractable code blocks (or JS-rendered
        # pages that embed content in the payload): scan full text with a
        # stricter threshold to keep precision.
        full = soup.get_text("\n")
        s = logginess(full)
        if s >= 8:
            log_lines = [l for l in full.splitlines()
                         if TS_RE.search(l) or LEVEL_RE.search(l) or SHELL_RE.search(l)]
            return {"log_lines_total": s, "best_block_score": 0,
                    "via": "fulltext", "sample": "\n".join(log_lines[:10])[:600]}
        return None
    return {"log_lines_total": total, "best_block_score": best_score,
            "via": "codeblock", "sample": best_block[:600]}


def main():
    urls = collect_urls()
    if os.environ.get("SMOKE_TEST"):
        urls = urls[:25]
    print(f"Assessing {len(urls)} candidate pages...")

    done = set()
    if OUT.exists():
        for line in OUT.read_text().splitlines():
            try:
                done.add(json.loads(line)["url"])
            except json.JSONDecodeError:
                continue

    hits = 0
    for i, item in enumerate(urls, 1):
        if item["url"] in done:
            continue
        result = assess(item["url"])
        rec = {**item, "log_bearing": result is not None, **(result or {})}
        with open(OUT, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        if result:
            hits += 1
            print(f"[{i}/{len(urls)}] LOGS({result['log_lines_total']:3d}) {item['title'][:60]}")
        if i % 50 == 0:
            print(f"  ...{i}/{len(urls)} assessed, {hits} log-bearing so far")
        time.sleep(0.7)

    rows = [json.loads(l) for l in OUT.read_text().splitlines()]
    bearing = sorted((r for r in rows if r.get("log_bearing")),
                     key=lambda r: -r.get("log_lines_total", 0))
    print(f"\nDONE: {len(bearing)} log-bearing candidates of {len(rows)} assessed")
    print("Top 15 by log content:")
    for r in bearing[:15]:
        print(f"  {r['log_lines_total']:4d} lines | {r['title'][:70]} | {r['url']}")
    print(f"\nFull shortlist: {OUT} — every candidate needs HUMAN verification")
    print("before annotation (extract logs faithfully, root cause from text).")


if __name__ == "__main__":
    main()
