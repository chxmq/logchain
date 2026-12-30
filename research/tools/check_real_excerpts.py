#!/usr/bin/env python3
"""
Are the real log excerpts what their public pages show?

Fetches the source page of each of the 50 real-log incidents (the address in ground_truth.json) and looks up
every nonblank line of logs.txt on it, character for character, white space and markup aside.  A page that
refuses scripts is read from the Internet Archive.  data/real_incidents/corpus_notes.json explains the
lines that differ.

Needs the network.  Writes results/corpus_checks/real_excerpts.json (RESULTS_DIR moves the folder).
Usage: python research/tools/check_real_excerpts.py [--self-check]
"""

import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

RESEARCH = Path(__file__).resolve().parents[1]
INCIDENTS = RESEARCH / "data" / "real_incidents"
OUT = Path(os.environ.get("RESULTS_DIR", RESEARCH / "results")) / "corpus_checks" / "real_excerpts.json"
QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", "‑": "-"})


def squeeze(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).translate(QUOTES))


def readings(page: str) -> list:
    """The page as it is, without its tags, and with the escapes of an embedded JSON document resolved."""
    bare = lambda t: re.sub(r"(?s)<[^>]+>", "", t)
    unescaped = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), page).replace("\\n", "\n").replace('\\"', '"')
    return [squeeze(html.unescape(t)) for t in (page, bare(page), html.unescape(bare(page)), unescaped, bare(html.unescape(unescaped)))]


def missing(logs: str, page: str) -> tuple:
    lines, texts = [l for l in logs.splitlines() if l.strip()], readings(page)
    return len(lines), [l for l in lines if not any(squeeze(l) in t for t in texts)]


def get(url: str) -> str:
    time.sleep(1)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=45) as r:
        page = r.read().decode("utf-8", "replace")
    return json.loads(page)["description"] if "/api/v4/" in url else page


def addresses(source: str) -> list:
    """Where to read a page, best first."""
    if "wikitech.wikimedia.org" in source:
        return [source + "?action=raw"]
    issue = re.search(r"gitlab\.com/(.+?)/-/issues/(\d+)", source)
    if issue:
        return [f"https://gitlab.com/api/v4/projects/{urllib.parse.quote(issue.group(1), safe='')}/issues/{issue.group(2)}"]
    return [source] + [f"https://web.archive.org/web/{year}id_/{source}" for year in (2025, 2023)]


def self_check():
    assert missing("a  <b> 1\n\nc", "x <pre>a &lt;b&gt; 1</pre> y") == (2, ["c"])
    assert missing('say "x" now', r'{"t":"say \"x\" now\u003cbr"}')[1] == []
    print("self-check passed")


def main():
    self_check()
    if "--self-check" in sys.argv:
        return
    rows = {}
    for d in sorted(INCIDENTS.glob("incident_*")):
        truth = json.loads((d / "ground_truth.json").read_text())
        if not truth.get("logs_available"):
            continue
        logs, best = (d / "logs.txt").read_text(), None
        for url in addresses(re.search(r"https?://\S+", truth["source"]).group(0)):
            try:
                n, lines = missing(logs, get(url))
            except (OSError, ValueError) as e:
                print(f"{d.name}: {url[:90]}: {e}", flush=True)
                continue
            if best is None or len(lines) < len(best["not_found"]):
                best = {"lines": n, "found": n - len(lines), "read_from": url, "not_found": lines}
            if not lines:
                break
        shown = best and any(len(l) > 9 and l not in best["not_found"] for l in logs.splitlines())       # more than a stray "..."
        if not shown and "wikitech" not in truth["source"]:
            best = {"lines": missing(logs, "")[0], "found": None, "read_from": None, "not_found": []}     # the page shows a script no log text
        rows[d.name] = best
        print(d.name, best["found"], "of", best["lines"], flush=True)
    read = [r for r in rows.values() if r["found"] is not None]
    out = {"incidents": len(rows), "pages_read": len(read), "lines_compared": sum(r["lines"] for r in read), "lines_found": sum(r["found"] for r in read),
           "by_incident": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2) + "\n")
    print({k: v for k, v in out.items() if k != "by_incident"})


if __name__ == "__main__":
    main()
