"""
Pydantic models for the LogChain pipeline.

Contains all data models for:
- Log parsing (LogEntry, LogChain)
- DAG construction (DAGNode, DAG)
- Context extraction (Context)
- RAG responses (SummaryResponse, SolutionQuery)
"""

import re

from pydantic import BaseModel, Field, field_validator
from typing import Optional
from datetime import datetime, timezone
from uuid import uuid4

# YYMMDD followed by a time separator (T or space): 081109T20:36:15, 081109 203615
_YYMMDD_RE = re.compile(r"^\d{6}[T ]\d{2}")
# Salvage patterns: small parser models sometimes emit the whole raw log line
# in the timestamp field. The timestamp is still there as a prefix, so match
# it and discard the trailing text instead of rejecting the entry outright.
_ISO_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
_SYSLOG_PREFIX_RE = re.compile(r"^([A-Z][a-z]{2} {1,2}\d{1,2})[T ](\d{2}:\d{2}:\d{2})")


def _strptime_yearless(value: str) -> datetime:
    """``datetime.strptime(value, "%b %d %H:%M:%S")``, written out.

    That call silently uses 1900 as the year; Python 3.13 deprecates parsing
    a day of month without a year (3.15 changes it).  Stating the 1900
    explicitly gives the same result for every input, including Feb 29
    failing (1900 is not a leap year), without depending on the default.
    """
    if not value[:1].isalpha():   # %b must match at the very start
        raise ValueError(f"time data {value!r} does not match format '%b %d %H:%M:%S'")
    return datetime.strptime(f"1900 {value}", "%Y %b %d %H:%M:%S")


# ---------------------------------------------------------------------------
# Log Parsing
# ---------------------------------------------------------------------------

class LogEntry(BaseModel):
    """Complete log entry — the only model actively used by the pipeline."""
    timestamp: datetime = Field(description="Timestamp of the log entry")
    message: str = Field(description="Log message content")
    level: str = Field(description="Log level")
    pid: str = Field("", description="Process ID of the application")
    component: str = Field("", description="Component/module generating the log")
    error_code: str = Field("", description="Error code if applicable")
    username: str = Field("", description="Username of the user generating the log")
    ip_address: str = Field("", description="IP address of the user generating the log")
    group: str = Field("", description="Group of the log entry")
    trace_id: str = Field("", description="Distributed tracing ID")
    request_id: str = Field("", description="Request ID of the user generating the log")

    @field_validator("timestamp", mode="before")
    @classmethod
    def validate_timestamp(cls, v: datetime | str) -> datetime:
        """Parse the timestamp and force tz-awareness.

        mode="before" is required: in the default (after) mode pydantic's own
        coercion rejects any non-ISO string before this validator runs, which
        silently disabled every fallback format below.

        Naive timestamps (without tzinfo) are assumed to be UTC.  Mixing
        naive and aware datetimes within a single LogChain would later
        explode in ``GraphGenerator._set_parent_child_relationships`` when
        sorting, so we normalise here once.
        """
        parsed: datetime | None = None
        if isinstance(v, datetime):
            parsed = v
        else:
            # Dot-separated dates (BGL-style: 2005.06.03 or 2005.06.03T15:42:50)
            # are common in HPC/system logs; normalise the date part to dashes
            # so the ISO parser accepts them.
            if isinstance(v, str) and len(v) >= 10 and v[:10].count(".") == 2 and v[:4].isdigit():
                v = v[:10].replace(".", "-") + v[10:]
            # Six-digit YYMMDD dates (HDFS-style: 081109T20:36:15 or
            # "081109 203615"): expand to a full year so ISO parsing works.
            if isinstance(v, str) and _YYMMDD_RE.match(v):
                v = f"20{v[0:2]}-{v[2:4]}-{v[4:6]}{v[6:]}"
            for fmt in (
                None,
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S.%f",
                "%b %d %H:%M:%S",
                "%a %b %d %H:%M:%S %Y",
                "%Y-%m-%d %H%M%S",
                "%Y-%m-%d_%H:%M:%S",  # Patroni underscore date: 2018-12-30_13:07:08
            ):
                try:
                    if fmt is None:
                        parsed = datetime.fromisoformat(v)
                    elif fmt == "%b %d %H:%M:%S":
                        parsed = _strptime_yearless(v).replace(year=datetime.now(timezone.utc).year)
                    else:
                        parsed = datetime.strptime(v, fmt)
                    break
                except (ValueError, TypeError):
                    continue
        if parsed is None and isinstance(v, str):
            m = _ISO_PREFIX_RE.match(v)
            if m:
                try:
                    parsed = datetime.fromisoformat(m.group(1).replace(" ", "T"))
                except ValueError:
                    pass
            if parsed is None:
                m = _SYSLOG_PREFIX_RE.match(v)
                if m:
                    try:
                        parsed = _strptime_yearless(f"{m.group(1)} {m.group(2)}")
                        parsed = parsed.replace(year=datetime.now(timezone.utc).year)
                    except ValueError:
                        pass
        if parsed is None:
            raise ValueError(f"timestamp '{v}' is not a valid ISO 8601 or common datetime format")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed


class LogChain(BaseModel):
    """Collection of log entries and parse metadata."""
    log_chain: list[LogEntry] = Field(description="List of log entries")
    total_lines: int = Field(0, description="Total lines received for parsing")
    parsed_lines: int = Field(0, description="Successfully parsed lines")
    parse_errors: list[str] = Field(default_factory=list, description="Per-line parse failures")


# ---------------------------------------------------------------------------
# DAG Construction
# ---------------------------------------------------------------------------

class DAGNode(BaseModel):
    """Node in a DAG-compatible correlation graph."""
    id: str = Field(description="Unique identifier of the node")
    parent_ids: list[str] = Field(default_factory=list, description="Unique identifiers of parent nodes")
    children: list[str] = Field(description="List of unique identifiers of the children nodes")
    log_entry: LogEntry = Field(description="Log entry information")


class DAG(BaseModel):
    """DAG-compatible correlation graph of log entries."""
    id: str = Field(default_factory=lambda: str(uuid4()))
    nodes: list[DAGNode] = Field(description="List of nodes in the graph")
    root_id: str = Field(description="Primary root node id (earliest root; kept for backward compatibility)")
    root_ids: list[str] = Field(default_factory=list, description="All in-degree-zero node ids; uncorrelated logs yield one root per node")
    root_cause: Optional[str] = Field(default=None, description="Root cause of the issue")
    leaf_ids: list[str] = Field(description="List of unique identifiers of the leaf nodes")


# ---------------------------------------------------------------------------
# Context Extraction
# ---------------------------------------------------------------------------

class Context(BaseModel):
    """Context information for the log chain"""
    dag_id: str = Field(description="Associated DAG identifier")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), description="Context creation timestamp")
    root_cause: str = Field(description="Root cause of the issue")
    causal_chain: list[str] = Field(description="Causal chain of the issue")


# ---------------------------------------------------------------------------
# RAG Responses
# ---------------------------------------------------------------------------

class SummaryResponse(BaseModel):
    summary: list[str] = Field(description="list of summary points extracted from logs")
    root_cause_expln: str = Field(description="Explanation of the identified root cause")
    severity: str = Field(description="Severity level of the issue")
    parse_failed: bool = Field(default=False, description="True if structured response parsing failed")


class SolutionQuery(BaseModel):
    context: str = Field(description="Context information for the query")
    query: str = Field(description="Generated or provided query text")
    response: str = Field(description="Solution response from the LLM")
    sources: list[str] = Field(default_factory=list, description="List of documentation sources used")
