"""Build a withheld-cause generation context for one incident.

The generator in this control must never see the diagnosis, so its context is
assembled deterministically, before any model is involved, from material that
cannot carry the cause:

  header   organization, incident date (when known), severity; the incident
           category is excluded because it names the fault class
  symptoms sentences of the postmortem's Description / Impact / Timeline /
           Summary / Outcome text that (a) share NO content word with the
           documented root cause and (b) contain no causal wording; the
           Root Cause / Direct cause / Category / Source sections, markdown
           links, and URLs are removed first

The filter reads the ground truth; the generator never does.  Because the
corpus postmortems are short and intertwine symptoms with causes, many
incidents keep only the header; that is reported, not hidden.
"""

import re

from check_log_leakage import content_words

CAUSE_LABELS = re.compile(r"^(root\s*cause|direct\s*cause|cause|conflict|category|source|trigger|"
                          r"resolution|fix|remediation|lessons?)\b", re.I)
KEEP_LABELS = re.compile(r"^(description|impact|timeline|summary|outcome|symptoms?|what happened)\b", re.I)
META_LABELS = re.compile(r"^(severity|date)\b", re.I)
CAUSAL = re.compile(r"\b(because|due to|caused|causes|causing|cause|root|triggered|trigger|"
                    r"result(ed|ing)? (from|of)|stemm(ed|ing)|identified|traced|attributed|why|"
                    r"bug|misconfigur\w*|mistake|error in|faulty|failed to)\b", re.I)
LABEL_LINE = re.compile(r"^\s*(?:#+\s*|\*\*)?([A-Za-z][A-Za-z /-]{1,40}?)(?:\*\*)?\s*:\s*(.*)$")
HEADING = re.compile(r"^\s*#+\s*(.+?)\s*$")
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
URL = re.compile(r"https?://\S+")


def symptom_sentences(postmortem: str, root_cause: str) -> list:
    rc_words = content_words(root_cause)
    kept, section = [], "keep"
    for raw in postmortem.splitlines():
        line = URL.sub("", LINK.sub(r"\1", raw)).strip().strip("*").strip()
        if not line:
            continue
        h = HEADING.match(raw.strip())
        if h and not LABEL_LINE.match(raw.strip()):
            name = h.group(1)
            section = "drop" if CAUSE_LABELS.match(name) else "keep"
            continue                                   # headings/titles carry no symptoms
        m = LABEL_LINE.match(line)
        if m and not line.startswith("-"):
            label, rest = m.group(1).strip(), m.group(2).strip()
            if CAUSE_LABELS.match(label) or META_LABELS.match(label):
                section = "drop" if CAUSE_LABELS.match(label) else section
                continue
            if KEEP_LABELS.match(label):
                section, line = "keep", rest
        if section == "drop" or not line:
            continue
        kept.append(line.lstrip("- "))
    sentences = re.split(r"(?<=[.!?;])\s+", " ".join(kept))
    return [s.strip() for s in sentences
            if s.strip() and not CAUSAL.search(s) and not (content_words(s) & rc_words)]


def withheld_context(metadata: dict, postmortem: str, root_cause: str) -> dict:
    date = metadata.get("date")
    header = f"Organization: {metadata.get('company', 'Unknown')}"
    if date and date.lower() != "unknown":
        header += f"; incident date: {date}"
    header += f"; severity: {metadata.get('severity', 'Unknown')}"
    symptoms = symptom_sentences(postmortem, root_cause)
    return {"header": header, "symptoms": " ".join(symptoms), "n_symptom_sentences": len(symptoms)}
