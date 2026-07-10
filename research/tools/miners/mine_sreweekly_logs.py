#!/usr/bin/env python3
"""
Mine SRE Weekly issue archives for postmortem articles with REAL log excerpts.

SRE Weekly (sreweekly.com) has curated incident/outage articles weekly since
2015 — a far larger engineering-blog pool than danluu's list, and blog posts
are the source family with by far the best genuine-log hit rate. This miner
walks issue pages, collects outbound article links, and scores each with the
same logginess assessor as mine_real_logs.py. Manual verification required
before anything enters the benchmark.

Usage:
  FROM_ISSUE=350 TO_ISSUE=524 uv run --with requests --with beautifulsoup4 \
      python research/tools/miners/mine_sreweekly_logs.py

Output: research/tools/reports/sreweekly_log_candidates.jsonl / _review.md
"""

import json
import os
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).parent))
from mine_real_logs import assess, UA  # same detector, same politeness

OUT_JSONL = Path(__file__).parent.parent / "reports" / "sreweekly_log_candidates.jsonl"
OUT_MD = Path(__file__).parent.parent / "reports" / "sreweekly_log_candidates_review.md"
FROM_ISSUE = int(os.environ.get("FROM_ISSUE", "350"))
TO_ISSUE = int(os.environ.get("TO_ISSUE", "524"))

SKIP_DOMAINS = (
    "sreweekly.com", "twitter.com", "x.com", "youtube.com", "youtu.be",
    "linkedin.com", "reddit.com", "news.ycombinator", "amazon.com/dp",
    "github.com/danluu", "codeberg.org/hjacobs", "surveymonkey", "usenix.org",
    "acm.org", "podcasts", "apple.com/podcast", "spotify.com",
)


def collect_issue_links(n: int) -> list:
    url = f"https://sreweekly.com/sre-weekly-issue-{n}/"
    try:
        r = requests.get(url, headers=UA, timeout=20)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception:
        return []
    content = soup.find(class_="entry-content") or soup
    out = []
    for a in content.find_all("a", href=True):
        href = a["href"]
        if not href.startswith("http"):
            continue
        if any(s in href for s in SKIP_DOMAINS):
            continue
        title = a.get_text(" ", strip=True)[:100] or href
        out.append({"issue": n, "title": title, "url": href.split("?")[0]})
    return out


def main():
    # collect
    seen, urls = set(), []
    for n in range(TO_ISSUE, FROM_ISSUE - 1, -1):
        links = collect_issue_links(n)
        fresh = 0
        for l in links:
            if l["url"] not in seen:
                seen.add(l["url"])
                urls.append(l)
                fresh += 1
        if n % 10 == 0:
            print(f"issue {n}: {len(urls)} unique urls so far")
        time.sleep(1)
    print(f"collected {len(urls)} unique candidate urls from issues {FROM_ISSUE}-{TO_ISSUE}")

    # skip anything already in the benchmark or previously assessed
    inc_dir = Path(__file__).resolve().parents[2] / "data" / "real_incidents"
    known = set()
    for gt in inc_dir.glob("incident_*/ground_truth.json"):
        known.add(json.loads(gt.read_text()).get("source", "").split("?")[0].rstrip("/"))
    prev = Path(__file__).parent.parent / "reports" / "real_log_candidates.jsonl"
    if prev.exists():
        for line in prev.read_text().splitlines():
            try:
                known.add(json.loads(line)["url"].split("?")[0].rstrip("/"))
            except Exception:
                pass
    urls = [u for u in urls if u["url"].rstrip("/") not in known]
    print(f"{len(urls)} after dedupe against corpus + previous mining")

    candidates = []
    for i, u in enumerate(urls, 1):
        res = assess(u["url"])
        if res:
            candidates.append({**u, **res})
        if i % 50 == 0:
            print(f"assessed {i}/{len(urls)}, log-bearing {len(candidates)}")
        time.sleep(1.5)

    candidates.sort(key=lambda c: -c["log_lines_total"])
    OUT_JSONL.parent.mkdir(exist_ok=True)
    with open(OUT_JSONL, "w") as f:
        for c in candidates:
            f.write(json.dumps(c) + "\n")
    with open(OUT_MD, "w") as f:
        f.write("# SRE Weekly article log candidates\n\n")
        f.write(f"{len(candidates)} of {len(urls)} assessed articles (issues "
                f"{FROM_ISSUE}-{TO_ISSUE}) contain log-like content. Verify genuine "
                "telemetry + documented root cause, then create `incident_2XX`.\n\n")
        f.write("| # | Score | Article | Verdict |\n|---|---|---|---|\n")
        for i, c in enumerate(candidates, 1):
            f.write(f"| {i} | {c['log_lines_total']} | [{c['title'][:70]}]({c['url']}) | |\n")
        f.write("\n## Captured samples\n\n")
        for i, c in enumerate(candidates, 1):
            f.write(f"### {i}. {c['title'][:90]} ({c['log_lines_total']} log-like lines, "
                    f"issue {c['issue']}, via {c['via']})\n{c['url']}\n\n```\n{c['sample']}\n```\n\n")
    print(f"wrote {len(candidates)} candidates")


if __name__ == "__main__":
    main()
