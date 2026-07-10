#!/usr/bin/env python3
"""
Mine GitLab's public production-incident tracker for real log excerpts.

gitlab-com/gl-infra/production is the public issue tracker where GitLab SRE
runs every production incident. Incident issues frequently embed genuine
telemetry (kibana excerpts, kubectl output, Postgres/patroni logs) in fenced
code blocks, plus a root-cause discussion. Third source family after
danluu/k8s.af (mine_real_logs.py) and Wikimedia (mine_wikitech_logs.py);
same logginess scoring, same rule: nothing enters the benchmark without
manual verification.

Usage:
  uv run --with requests python research/tools/miners/mine_gitlab_logs.py
  MAX_PAGES=5 ... (limit API pages; 100 issues/page)

Output: research/tools/reports/gitlab_log_candidates.jsonl
        research/tools/reports/gitlab_log_candidates_review.md
"""

import json
import os
import re
import time
from pathlib import Path

import requests

API = "https://gitlab.com/api/v4/projects/gitlab-com%2Fgl-infra%2Fproduction/issues"
UA = {"User-Agent": "LogChain-ResearchCollector/2.0 (+https://github.com/KTS-o7/graph-rca)"}
OUT_JSONL = Path(__file__).parent.parent / "reports" / f"gitlab_log_candidates_{os.environ.get('SORT','desc')}_{os.environ.get('START_PAGE','1')}.jsonl"
OUT_MD = Path(__file__).parent.parent / "reports" / f"gitlab_log_candidates_review_{os.environ.get('SORT','desc')}_{os.environ.get('START_PAGE','1')}.md"
MAX_PAGES = int(os.environ.get("MAX_PAGES", "20"))
START_PAGE = int(os.environ.get("START_PAGE", "1"))
SORT = os.environ.get("SORT", "desc")

TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}|\b\d{2}:\d{2}:\d{2}[.,]\d+|\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}")
LEVEL_RE = re.compile(r"\b(INFO|WARN(ING)?|ERROR|FATAL|CRITICAL|DEBUG|PANIC|TRACE)\b")
SHELL_RE = re.compile(r"^\s*[$#>]\s+\w|kubectl |systemctl |journalctl |Traceback \(most recent|panic:|goroutine \d+", re.MULTILINE)
FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
RC_SECTION_RE = re.compile(r"(root cause|what went wrong|why did it happen)", re.I)


def logginess(text: str) -> int:
    lines = [l for l in text.splitlines() if l.strip()]
    return sum(1 for l in lines
               if TS_RE.search(l) or LEVEL_RE.search(l) or SHELL_RE.search(l))


def assess(issue: dict) -> dict | None:
    desc = issue.get("description") or ""
    blocks = FENCE_RE.findall(desc)
    best_block, best_score, total = "", 0, 0
    for b in blocks:
        if len(b) < 80:
            continue
        s = logginess(b)
        total += s
        if s > best_score:
            best_score, best_block = s, b
    if total < 4:
        return None
    return {
        "title": issue["title"],
        "url": issue["web_url"],
        "iid": issue["iid"],
        "created": issue["created_at"][:10],
        "labels": [l for l in issue.get("labels", []) if "severity" in l or "Incident" in l or "incident" in l],
        "log_lines_total": total,
        "best_block_score": best_score,
        "n_blocks": len(blocks),
        "has_root_cause_section": bool(RC_SECTION_RE.search(desc)),
        "sample": best_block[:600],
    }


def main():
    candidates, scanned = [], 0
    for page in range(START_PAGE, START_PAGE + MAX_PAGES):
        try:
            r = requests.get(API, params={
                "labels": "incident", "state": "closed",
                "per_page": 100, "page": page,
                "order_by": "created_at", "sort": SORT,
            }, headers=UA, timeout=30)
            if r.status_code == 429:
                print(f"rate limited at page {page}; sleeping 60s")
                time.sleep(60)
                continue
            r.raise_for_status()
            issues = r.json()
        except Exception as e:
            print(f"page {page} failed: {e}; stopping")
            break
        if not issues:
            break
        for issue in issues:
            scanned += 1
            hit = assess(issue)
            if hit:
                candidates.append(hit)
        print(f"page {page}: scanned {scanned}, log-bearing so far {len(candidates)}")
        time.sleep(2)

    candidates.sort(key=lambda c: (-int(c["has_root_cause_section"]), -c["log_lines_total"]))
    OUT_JSONL.parent.mkdir(exist_ok=True)
    with open(OUT_JSONL, "w") as f:
        for c in candidates:
            f.write(json.dumps(c) + "\n")

    with open(OUT_MD, "w") as f:
        f.write("# GitLab production-incident log candidates\n\n")
        f.write(f"{len(candidates)} of {scanned} scanned incident issues contain log-like "
                "fenced blocks (same detector family as the wikitech/danluu miners). "
                "Sorted: root-cause-section first, then log volume. Verify each is GENUINE "
                "incident telemetry with a documented root cause (not config, runbook "
                "commands, or the causal diff itself), then create `incident_2XX` entries.\n\n")
        f.write("| # | Score | RC section? | Issue | Verdict |\n|---|---|---|---|---|\n")
        for i, c in enumerate(candidates, 1):
            f.write(f"| {i} | {c['log_lines_total']} | {'yes' if c['has_root_cause_section'] else 'no'} "
                    f"| [{c['title'][:70]}]({c['url']}) | |\n")
        f.write("\n## Captured samples\n\n")
        for i, c in enumerate(candidates, 1):
            f.write(f"### {i}. {c['title'][:90]} ({c['log_lines_total']} log-like lines, {c['created']})\n"
                    f"{c['url']}\n\n```\n{c['sample']}\n```\n\n")
    print(f"\nwrote {len(candidates)} candidates -> {OUT_JSONL.name}, {OUT_MD.name}")


if __name__ == "__main__":
    main()
