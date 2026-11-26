/**
 * Typed client for the LogChain API.
 *
 * The types mirror app/backend/app/api/schemas.py field for field.
 * Credentials travel in a request header only (never a cookie), every
 * request has a deadline, and every failure surfaces as one `ApiError`.
 */
import { local, session } from "./lib/storage";

// --- service -----------------------------------------------------------------

export type AuthMode = "key" | "session";
export type PipelineProfile = "hardened" | "benchmark";

export interface Limits {
  max_upload_bytes: number;
  max_log_lines: number;
  max_doc_files: number;
  max_doc_bytes: number;
  max_docs_request_bytes: number;
  doc_extensions: string[];
}

export interface Retention {
  /** 0 means kept until deleted. */
  analysis_hours: number;
  /** 0 means kept until deleted. */
  doc_hours: number;
}

export interface Config {
  version: string;
  auth_mode: AuthMode;
  pipeline_profile: PipelineProfile;
  limits: Limits;
  retention: Retention;
  rag_min_similarity: number;
  poll_interval_ms: number;
}

export interface Session {
  token: string;
  expires_at: string;
}

export interface Health {
  status: "ok" | "degraded";
  version: string;
  services: { database: "ok" | "unavailable"; model: "ok" | "failing" | "unknown" };
  jobs: { running: number; queued: number };
}

// --- analyses ----------------------------------------------------------------

export type AnalysisStatus = "queued" | "running" | "completed" | "failed" | "cancelled";
export type Severity = "Critical" | "High" | "Medium" | "Low" | "Unknown";
export type WindowMode = "auto" | "head" | "tail";
export type WindowStrategy = "all" | "around_first_error" | "tail" | "head";
export type LlmStatus = "ok" | "degraded" | "unavailable" | "budget_exhausted";
export type TsQuality =
  | "explicit"
  | "inferred_year"
  | "inferred_date"
  | "inherited"
  | "time_only"
  | "none"
  | "as_parsed";

export interface Progress {
  done: number;
  total: number;
}

export interface FileInfo {
  name: string;
  bytes: number;
}

export interface ErrorInfo {
  code: string;
  message: string;
}

export interface Note {
  code: string;
  message: string;
}

export interface InputInfo {
  total_lines: number;
  encoding: string;
  compressed: boolean;
  folded_lines: number;
  redactions: number;
}

export interface WindowInfo {
  strategy: WindowStrategy;
  first_line: number;
  last_line: number;
  records_total: number;
  records_analysed: number;
  truncated: boolean;
  anchor_line: number | null;
}

export interface ParseInfo {
  events: number;
  by_model: number;
  by_rule: number;
  verbatim: number;
  model_values_rejected: number;
  batches: number;
  failed_batches: number;
  llm_status: LlmStatus;
  model_calls: number;
}

export interface RootCause {
  seq: number;
  line: number;
  timestamp: string | null;
  level: string;
  component: string;
  message: string;
  /** The rule that selected this event. */
  rule: string;
}

export interface SummaryInfo {
  status: "ok" | "unavailable" | "invalid";
  points: string[];
  root_cause: string;
  severity: Severity;
  detail: string;
  context_truncated: boolean;
  lines_in_context: number;
  lines_total: number;
}

export interface TimelineEvent {
  seq: number;
  /** Line number in the uploaded file. */
  line: number;
  timestamp: string | null;
  ts_quality: TsQuality;
  level: string;
  component: string;
  message: string;
  trace_id: string;
  request_id: string;
  /** seq of the events this one is chained to. */
  parents: number[];
  origin: "model" | "rule" | "verbatim" | "core";
  /** Error-level: eligible as the heuristic root cause. */
  candidate: boolean;
  chain_root: boolean;
}

export interface AnalysisResult {
  profile: PipelineProfile;
  input: InputInfo;
  window: WindowInfo;
  parse: ParseInfo;
  heuristic_root_cause: RootCause | null;
  summary: SummaryInfo;
  timeline: TimelineEvent[];
  notes: Note[];
  timings_ms: Record<string, number>;
}

export interface Source {
  doc_id: string;
  name: string;
  chunk: number;
  score: number;
  /** Whether this chunk was given to the model. */
  used: boolean;
}

export interface Resolution {
  root_cause: string;
  /** Model-written Markdown.  Untrusted. */
  solution: string;
  grounded: boolean;
  sources: Source[];
  similarity_threshold: number;
  notes: string[];
  created_at: string;
}

export interface Analysis {
  analysis_id: string;
  status: AnalysisStatus;
  phase: string | null;
  progress: Progress | null;
  created_at: string | null;
  updated_at: string | null;
  expires_at: string | null;
  file: FileInfo | null;
  error: ErrorInfo | null;
  result: AnalysisResult | null;
  resolution: Resolution | null;
}

export interface AnalysisListItem {
  analysis_id: string;
  status: AnalysisStatus;
  phase: string | null;
  created_at: string | null;
  updated_at: string | null;
  expires_at: string | null;
  file: FileInfo | null;
  error: ErrorInfo | null;
  severity: Severity | null;
  root_cause: string | null;
  truncated: boolean | null;
  has_resolution: boolean;
}

// --- documentation -------------------------------------------------------------

export interface DocInfo {
  doc_id: string;
  name: string;
  bytes: number;
  chunks: number;
  status: "indexing" | "ready";
  created_at: string;
  expires_at: string | null;
}

export interface DocUsage {
  docs: number;
  chunks: number;
  max_docs: number;
  max_chunks: number;
}

export interface DocList {
  docs: DocInfo[];
  usage: DocUsage;
}

export interface DocUploadResult {
  indexed: { doc_id: string; name: string; chunks: number }[];
  skipped: { name: string; reason: string; doc_id?: string | null }[];
  rejected: { name: string; reason: string }[];
}

export interface DeletedData {
  analyses: number;
  docs: number;
  chunks: number;
}

// --- errors ----------------------------------------------------------------------

/**
 * Every failed request.  `status` is 0 when no response arrived (`code` is
 * then "network" or "timeout"); otherwise `code` and `detail` come from the
 * server's `{detail, code}` body and `retryAfter` (seconds) from its header.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: string;
  readonly retryAfter: number | null;

  constructor(status: number, code: string, detail: string, retryAfter: number | null = null) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}

export function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

const TERMINAL: ReadonlySet<AnalysisStatus> = new Set<AnalysisStatus>(["completed", "failed", "cancelled"]);

export function isTerminal(status: AnalysisStatus): boolean {
  return TERMINAL.has(status);
}

// --- credentials -------------------------------------------------------------------

const SESSION_KEY = "logchain.session";
const API_KEY_KEY = "logchain.api-key";
/** Renew a session this long before the server would reject it. */
const SESSION_MARGIN_MS = 60_000;

function readSession(): Session | null {
  const raw = local.get(SESSION_KEY);
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (isRecord(parsed) && typeof parsed.token === "string" && typeof parsed.expires_at === "string") {
      return { token: parsed.token, expires_at: parsed.expires_at };
    }
  } catch {
    // Corrupt entry: fall through and mint a new session.
  }
  return null;
}

function clearSession(): void {
  local.remove(SESSION_KEY);
}

export function hasApiKey(): boolean {
  return Boolean(session.get(API_KEY_KEY) ?? local.get(API_KEY_KEY));
}

/** Keep the key for this tab; `remember` also keeps it for this device. */
export function setApiKey(key: string, remember: boolean): void {
  session.set(API_KEY_KEY, key);
  if (remember) local.set(API_KEY_KEY, key);
  else local.remove(API_KEY_KEY);
}

export function clearApiKey(): void {
  session.remove(API_KEY_KEY);
  local.remove(API_KEY_KEY);
}

export type KeyProblem = "missing" | "rejected";

let unauthorized: (problem: KeyProblem) => void = () => {};

/** Called when there is no access key yet, or the server rejected ours. */
export function onUnauthorized(handler: (problem: KeyProblem) => void): void {
  unauthorized = handler;
}

// --- transport -----------------------------------------------------------------------

const BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/+$/, "");
const DEFAULT_TIMEOUT_MS = 20_000;
const HEALTH_TIMEOUT_MS = 8_000;
const UPLOAD_TIMEOUT_MS = 120_000;
const DOCS_TIMEOUT_MS = 180_000;
const RESOLUTION_TIMEOUT_MS = 240_000;

interface RequestOptions {
  body?: FormData;
  signal?: AbortSignal;
  timeoutMs?: number;
  /** Send credentials (default) or call a public endpoint. */
  auth?: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** `Retry-After` as seconds: either a number or an HTTP date. */
export function parseRetryAfter(value: string | null): number | null {
  if (!value) return null;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, Math.ceil(seconds));
  const date = Date.parse(value);
  if (Number.isNaN(date)) return null;
  return Math.max(0, Math.ceil((date - Date.now()) / 1000));
}

async function toApiError(response: Response): Promise<ApiError> {
  let detail = `The server answered ${response.status}`;
  let code = `http_${response.status}`;
  try {
    const body: unknown = await response.json();
    if (isRecord(body)) {
      if (typeof body.detail === "string" && body.detail) detail = body.detail;
      if (typeof body.code === "string" && body.code) code = body.code;
    }
  } catch {
    // Not JSON (a proxy's error page, say): keep the generic message.
  }
  return new ApiError(response.status, code, detail, parseRetryAfter(response.headers.get("Retry-After")));
}

async function send<T>(method: string, path: string, headers: Record<string, string>, options: RequestOptions): Promise<T> {
  const controller = new AbortController();
  const external = options.signal;
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  const forward = () => controller.abort();
  if (external?.aborted) controller.abort();
  else external?.addEventListener("abort", forward, { once: true });

  try {
    const response = await fetch(`${BASE}${path}`, {
      method,
      headers,
      body: options.body,
      signal: controller.signal,
      credentials: "omit",
      cache: "no-store",
    });
    if (!response.ok) throw await toApiError(response);
    if (response.status === 204) return undefined as T;
    try {
      return (await response.json()) as T;
    } catch {
      throw new ApiError(response.status, "bad_response", "The server sent a response this page could not read");
    }
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (external?.aborted) throw new DOMException("The request was cancelled", "AbortError");
    if (timedOut) throw new ApiError(0, "timeout", "The server took too long to respond");
    throw new ApiError(0, "network", "Cannot reach the server");
  } finally {
    clearTimeout(timer);
    external?.removeEventListener("abort", forward);
  }
}

let configPromise: Promise<Config> | null = null;

/** Public service configuration; fetched once and shared. */
export function loadConfig(): Promise<Config> {
  configPromise ??= send<Config>("GET", "/api/config", {}, {}).catch((error: unknown) => {
    configPromise = null;
    throw error;
  });
  return configPromise;
}

let minting: Promise<string> | null = null;

async function sessionToken(): Promise<string> {
  const current = readSession();
  if (current && Date.parse(current.expires_at) - Date.now() > SESSION_MARGIN_MS) return current.token;
  // Concurrent callers share one mint instead of each creating a session.
  minting ??= send<Session>("POST", "/api/session", {}, {})
    .then((created) => {
      local.set(SESSION_KEY, JSON.stringify(created));
      return created.token;
    })
    .finally(() => {
      minting = null;
    });
  return minting;
}

async function credentials(mode: AuthMode): Promise<Record<string, string>> {
  if (mode === "session") return { Authorization: `Bearer ${await sessionToken()}` };
  const key = session.get(API_KEY_KEY) ?? local.get(API_KEY_KEY);
  if (!key) {
    unauthorized("missing");
    throw new ApiError(401, "key_required", "Enter the access key to continue");
  }
  return { "X-API-Key": key };
}

async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  if (options.auth === false) return send<T>(method, path, {}, options);
  const { auth_mode: mode } = await loadConfig();
  for (let attempt = 0; ; attempt += 1) {
    const headers = await credentials(mode);
    try {
      return await send<T>(method, path, headers, options);
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 401) throw error;
      if (mode === "session" && error.code === "session_required" && attempt === 0) {
        // The server no longer accepts our session (expired, or its secret
        // changed).  Mint one new session and retry exactly once.
        clearSession();
        continue;
      }
      if (mode === "key") {
        clearApiKey();
        unauthorized("rejected");
      }
      throw error;
    }
  }
}

/** Forget cached configuration and in-flight state (sign-out, tests). */
export function resetClient(): void {
  configPromise = null;
  minting = null;
  unauthorized = () => {};
}

// --- endpoints -----------------------------------------------------------------------

export function getHealth(signal?: AbortSignal): Promise<Health> {
  return request<Health>("GET", "/api/health", { auth: false, signal, timeoutMs: HEALTH_TIMEOUT_MS });
}

export async function listAnalyses(signal?: AbortSignal): Promise<AnalysisListItem[]> {
  const body = await request<{ analyses: AnalysisListItem[] }>("GET", "/api/analyses", { signal });
  return body.analyses;
}

/** Queue a log.  Returns at once; follow it with `pollAnalysis`. */
export function createAnalysis(file: File, window: WindowMode, signal?: AbortSignal): Promise<Analysis> {
  const form = new FormData();
  form.append("file", file, file.name);
  form.append("window", window);
  return request<Analysis>("POST", "/api/analyses", { body: form, signal, timeoutMs: UPLOAD_TIMEOUT_MS });
}

export function getAnalysis(id: string, signal?: AbortSignal): Promise<Analysis> {
  return request<Analysis>("GET", `/api/analyses/${encodeURIComponent(id)}`, { signal });
}

export function cancelAnalysis(id: string): Promise<Analysis> {
  return request<Analysis>("POST", `/api/analyses/${encodeURIComponent(id)}/cancel`);
}

export function deleteAnalysis(id: string): Promise<void> {
  return request<void>("DELETE", `/api/analyses/${encodeURIComponent(id)}`);
}

/** Aborting `signal` stops the request and the model call behind it. */
export function createResolution(id: string, signal?: AbortSignal): Promise<Resolution> {
  return request<Resolution>("POST", `/api/analyses/${encodeURIComponent(id)}/resolution`, {
    signal,
    timeoutMs: RESOLUTION_TIMEOUT_MS,
  });
}

export function listDocs(signal?: AbortSignal): Promise<DocList> {
  return request<DocList>("GET", "/api/docs", { signal });
}

export function uploadDocs(files: File[]): Promise<DocUploadResult> {
  const form = new FormData();
  for (const file of files) form.append("files", file, file.name);
  return request<DocUploadResult>("POST", "/api/docs", { body: form, timeoutMs: DOCS_TIMEOUT_MS });
}

export function deleteDoc(id: string): Promise<void> {
  return request<void>("DELETE", `/api/docs/${encodeURIComponent(id)}`);
}

export function deleteAllData(): Promise<DeletedData> {
  return request<DeletedData>("DELETE", "/api/data");
}

// --- polling -------------------------------------------------------------------------

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException("The request was cancelled", "AbortError"));
      return;
    }
    const done = () => {
      signal.removeEventListener("abort", stop);
      resolve();
    };
    const timer = setTimeout(done, ms);
    const stop = () => {
      clearTimeout(timer);
      reject(new DOMException("The request was cancelled", "AbortError"));
    };
    signal.addEventListener("abort", stop, { once: true });
  });
}

interface PollOptions {
  intervalMs: number;
  signal: AbortSignal;
  onUpdate: (analysis: Analysis) => void;
  /** Consecutive failed polls tolerated before giving up. */
  maxFailures?: number;
}

/**
 * Follow an analysis until it reaches a terminal status and return it.
 *
 * A rate-limited or busy server is waited out for as long as it asks
 * (`Retry-After`); a network blip backs off and tries again.  Only an
 * answer that cannot improve — the analysis is gone, or we are no longer
 * allowed to see it — ends the poll early.
 */
export async function pollAnalysis(id: string, options: PollOptions): Promise<Analysis> {
  const maxFailures = options.maxFailures ?? 30;
  let failures = 0;
  for (;;) {
    let wait = options.intervalMs;
    try {
      const analysis = await getAnalysis(id, options.signal);
      failures = 0;
      options.onUpdate(analysis);
      if (isTerminal(analysis.status)) return analysis;
    } catch (error) {
      if (isAbort(error)) throw error;
      const fatal = error instanceof ApiError && [401, 403, 404, 422].includes(error.status);
      failures += 1;
      if (fatal || failures > maxFailures) throw error;
      wait =
        error instanceof ApiError && error.retryAfter !== null
          ? Math.min(error.retryAfter, 60) * 1000
          : Math.min(options.intervalMs * 2 ** Math.min(failures, 4), 15_000);
    }
    await sleep(wait, options.signal);
  }
}
