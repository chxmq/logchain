import { vi } from "vitest";
import type { Analysis, AnalysisResult, Config } from "../api";

export const CONFIG: Config = {
  version: "0.2.0",
  auth_mode: "session",
  pipeline_profile: "hardened",
  limits: {
    max_upload_bytes: 1024,
    max_log_lines: 500,
    max_doc_files: 2,
    max_doc_bytes: 512,
    max_docs_request_bytes: 800,
    doc_extensions: [".md", ".txt"],
  },
  retention: { analysis_hours: 72, doc_hours: 168 },
  rag_min_similarity: 0.5,
  poll_interval_ms: 1,
};

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export interface Call {
  method: string;
  path: string;
  headers: Record<string, string>;
}

type Handler = (call: Call) => Response | Promise<Response>;

/** Replace fetch with a router; returns the list of calls made. */
export function mockFetch(handler: Handler): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input), "http://localhost");
      const headers = Object.fromEntries(new Headers(init?.headers).entries());
      const call = { method: (init?.method ?? "GET").toUpperCase(), path: url.pathname, headers };
      calls.push(call);
      if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
      return handler(call);
    }),
  );
  return calls;
}

/** A response that arrives only when `release` is called. */
export function deferred(): { promise: Promise<Response>; release: (response: Response) => void } {
  let release: (response: Response) => void = () => {};
  const promise = new Promise<Response>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

export function result(overrides: Partial<AnalysisResult> = {}): AnalysisResult {
  return {
    profile: "hardened",
    input: { total_lines: 5, encoding: "utf-8", compressed: false, folded_lines: 0, redactions: 0 },
    window: {
      strategy: "all",
      first_line: 1,
      last_line: 5,
      records_total: 5,
      records_analysed: 5,
      truncated: false,
      anchor_line: null,
    },
    parse: {
      events: 3,
      by_model: 3,
      by_rule: 0,
      verbatim: 0,
      model_values_rejected: 0,
      batches: 1,
      failed_batches: 0,
      llm_status: "ok",
      model_calls: 2,
    },
    heuristic_root_cause: {
      seq: 2,
      line: 3,
      timestamp: "2024-05-01T10:00:05+00:00",
      level: "ERROR",
      component: "db",
      message: "connection refused to primary",
      rule: "earliest error-level event that nothing earlier in its correlation chain leads to",
    },
    summary: {
      status: "ok",
      points: ["Database refused connections"],
      root_cause: "The primary database stopped accepting connections",
      severity: "High",
      detail: "",
      context_truncated: false,
      lines_in_context: 3,
      lines_total: 3,
    },
    timeline: [
      {
        seq: 1, line: 1, timestamp: "2024-05-01T10:00:00+00:00", ts_quality: "explicit", level: "INFO",
        component: "api", message: "service started", trace_id: "", request_id: "", parents: [],
        origin: "model", candidate: false, chain_root: true,
      },
      {
        seq: 2, line: 3, timestamp: "2024-05-01T10:00:05+00:00", ts_quality: "explicit", level: "ERROR",
        component: "db", message: "connection refused to primary", trace_id: "t-2", request_id: "", parents: [],
        origin: "model", candidate: true, chain_root: true,
      },
      {
        seq: 3, line: 5, timestamp: "2024-05-01T10:00:09+00:00", ts_quality: "inherited", level: "CRITICAL",
        component: "api", message: "all requests failing", trace_id: "t-2", request_id: "", parents: [2],
        origin: "model", candidate: true, chain_root: false,
      },
    ],
    notes: [{ code: "windowed", message: "Analysed lines 1-5 (5 of 5 records)" }],
    timings_ms: { total: 1200 },
    ...overrides,
  };
}

export function analysis(id: string, overrides: Partial<Analysis> = {}): Analysis {
  return {
    analysis_id: id,
    status: "completed",
    phase: "completed",
    progress: { done: 1, total: 1 },
    created_at: "2024-05-01T10:01:00+00:00",
    updated_at: "2024-05-01T10:01:02+00:00",
    expires_at: null,
    file: { name: `${id}.log`, bytes: 300 },
    error: null,
    result: result(),
    resolution: null,
    ...overrides,
  };
}
