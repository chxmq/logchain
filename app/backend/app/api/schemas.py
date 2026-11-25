"""Response shapes.  These are the API contract: the OpenAPI document is
generated from them, and the frontend's types mirror them field for field."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

AnalysisStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
Severity = Literal["Critical", "High", "Medium", "Low", "Unknown"]


class ErrorBody(BaseModel):
    detail: str
    code: str


# --- service -------------------------------------------------------------------

class Limits(BaseModel):
    max_upload_bytes: int
    max_log_lines: int
    max_doc_files: int
    max_doc_bytes: int
    max_docs_request_bytes: int
    doc_extensions: list[str]


class Retention(BaseModel):
    analysis_hours: int = Field(description="0 means kept until deleted")
    doc_hours: int = Field(description="0 means kept until deleted")


class ConfigResponse(BaseModel):
    version: str
    auth_mode: Literal["key", "session"]
    pipeline_profile: Literal["hardened", "benchmark"]
    limits: Limits
    retention: Retention
    rag_min_similarity: float
    poll_interval_ms: int


class SessionResponse(BaseModel):
    token: str
    expires_at: datetime


class HealthServices(BaseModel):
    database: Literal["ok", "unavailable"]
    model: Literal["ok", "failing", "unknown"] = Field(
        description="From the outcome of real calls; the service never probes the model endpoint")


class HealthJobs(BaseModel):
    running: int
    queued: int


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    services: HealthServices
    jobs: HealthJobs


# --- analyses ---------------------------------------------------------------------

class Progress(BaseModel):
    done: int
    total: int


class FileInfo(BaseModel):
    name: str
    bytes: int


class ErrorInfo(BaseModel):
    code: str
    message: str


class Note(BaseModel):
    code: str
    message: str


class InputInfo(BaseModel):
    total_lines: int
    encoding: str
    compressed: bool
    folded_lines: int
    redactions: int


class WindowInfo(BaseModel):
    strategy: Literal["all", "around_first_error", "tail", "head"]
    first_line: int
    last_line: int
    records_total: int
    records_analysed: int
    truncated: bool
    anchor_line: int | None = None


class ParseInfo(BaseModel):
    events: int
    by_model: int
    by_rule: int
    verbatim: int
    model_values_rejected: int
    batches: int
    failed_batches: int
    llm_status: Literal["ok", "degraded", "unavailable", "budget_exhausted"]
    model_calls: int


class RootCause(BaseModel):
    seq: int
    line: int
    timestamp: str | None
    level: str
    component: str
    message: str
    rule: str = Field(description="The rule that selected this event")


class SummaryInfo(BaseModel):
    status: Literal["ok", "unavailable", "invalid"]
    points: list[str]
    root_cause: str
    severity: Severity
    detail: str
    context_truncated: bool
    lines_in_context: int
    lines_total: int


class TimelineEvent(BaseModel):
    seq: int
    line: int = Field(description="Line number in the uploaded file")
    timestamp: str | None
    ts_quality: Literal["explicit", "inferred_year", "inferred_date", "inherited", "time_only", "none", "as_parsed"]
    level: str
    component: str
    message: str
    trace_id: str
    request_id: str
    parents: list[int] = Field(description="seq of the events this one is chained to")
    origin: Literal["model", "rule", "verbatim", "core"]
    candidate: bool = Field(description="Error-level: eligible as the heuristic root cause")
    chain_root: bool


class AnalysisResult(BaseModel):
    profile: Literal["hardened", "benchmark"]
    input: InputInfo
    window: WindowInfo
    parse: ParseInfo
    heuristic_root_cause: RootCause | None
    summary: SummaryInfo
    timeline: list[TimelineEvent]
    notes: list[Note]
    timings_ms: dict[str, int]


class Source(BaseModel):
    doc_id: str
    name: str
    chunk: int
    score: float
    used: bool = Field(description="Whether this chunk was given to the model")


class Resolution(BaseModel):
    root_cause: str
    solution: str = Field(description="Model-written Markdown.  Untrusted: review before running anything")
    grounded: bool = Field(description="True if at least one documentation chunk was given to the model")
    sources: list[Source]
    similarity_threshold: float
    notes: list[str]
    created_at: datetime


class Analysis(BaseModel):
    analysis_id: str
    status: AnalysisStatus
    phase: str | None = None
    progress: Progress | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None
    file: FileInfo | None = None
    error: ErrorInfo | None = None
    result: AnalysisResult | None = None
    resolution: Resolution | None = None


class AnalysisListItem(BaseModel):
    analysis_id: str
    status: AnalysisStatus
    phase: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None
    file: FileInfo | None = None
    error: ErrorInfo | None = None
    severity: Severity | None = None
    root_cause: str | None = None
    truncated: bool | None = None
    has_resolution: bool = False


class AnalysisList(BaseModel):
    analyses: list[AnalysisListItem]


# --- documentation -----------------------------------------------------------------

class DocInfo(BaseModel):
    doc_id: str
    name: str
    bytes: int
    chunks: int
    status: Literal["indexing", "ready"]
    created_at: datetime
    expires_at: datetime | None = None


class DocUsage(BaseModel):
    docs: int
    chunks: int
    max_docs: int
    max_chunks: int


class DocList(BaseModel):
    docs: list[DocInfo]
    usage: DocUsage


class IndexedDoc(BaseModel):
    doc_id: str
    name: str
    chunks: int


class SkippedDoc(BaseModel):
    name: str
    reason: str
    doc_id: str | None = None


class RejectedDoc(BaseModel):
    name: str
    reason: str


class DocUploadResult(BaseModel):
    indexed: list[IndexedDoc]
    skipped: list[SkippedDoc]
    rejected: list[RejectedDoc]


class DeletedData(BaseModel):
    analyses: int
    docs: int
    chunks: int
