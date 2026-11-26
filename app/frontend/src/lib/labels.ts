/** Wording for the values the API reports.  Kept apart from the components
 * so the same phrase is used everywhere and can be tested directly. */
import type { Analysis, Config, Health, LlmStatus, TsQuality, WindowInfo } from "../api";
import { formatHours } from "./format";

export function phaseLabel(analysis: Analysis): string {
  const progress = analysis.progress;
  switch (analysis.phase) {
    case "queued":
      return "Queued";
    case "reading":
      return "Reading the file";
    case "parsing":
      return progress && progress.total > 0
        ? `Parsing lines (batch ${Math.min(progress.done, progress.total)} of ${progress.total})`
        : "Parsing lines";
    case "correlating":
      return "Correlating events";
    case "summarising":
      return "Writing the summary";
    default:
      return analysis.status === "queued" ? "Queued" : "Working";
  }
}

export function windowLabel(window: WindowInfo, totalLines: number): string {
  const range = `lines ${window.first_line.toLocaleString()}–${window.last_line.toLocaleString()} of ${totalLines.toLocaleString()}`;
  switch (window.strategy) {
    case "all":
      return `Analysed the whole file (${totalLines.toLocaleString()} lines)`;
    case "around_first_error":
      return `Analysed ${range}: a window around the first error${
        window.anchor_line === null ? "" : ` (line ${window.anchor_line.toLocaleString()})`
      }`;
    case "tail":
      return `Analysed ${range}: the end of the file`;
    case "head":
      return `Analysed ${range}: the start of the file`;
  }
}

const MODEL_STATUS: Record<LlmStatus, string> = {
  ok: "available",
  degraded: "failed on some batches",
  unavailable: "unreachable",
  budget_exhausted: "daily budget spent",
};

export function modelStatusLabel(status: LlmStatus): string {
  return MODEL_STATUS[status];
}

const TIME_HINT: Record<TsQuality, string> = {
  explicit: "",
  as_parsed: "",
  inferred_year: "The line gives no year; it was inferred from neighbouring lines",
  inferred_date: "The line gives only a time of day; the date was inferred from neighbouring lines",
  inherited: "The line has no timestamp; it takes the time of the line before it",
  time_only: "The log carries no dates; only the time of day is known",
  none: "The log has no timestamps; this is its position in the file",
};

export function timeHint(quality: TsQuality): string {
  return TIME_HINT[quality];
}

export type HealthView = { state: "unknown" | "online" | "degraded" | "unreachable"; detail: string };

export function healthView(health: Health): HealthView {
  const problems: string[] = [];
  if (health.services.database !== "ok") problems.push("database unavailable");
  if (health.services.model === "failing") problems.push("model endpoint failing");
  if (problems.length > 0 || health.status !== "ok") {
    return { state: "degraded", detail: problems.join(", ") || "service degraded" };
  }
  // The server never probes the model; "unknown" just means no call has been made yet.
  return { state: "online", detail: health.services.model === "unknown" ? "model not used yet" : "" };
}

/** What happens to an uploaded log, built from what the server reports. */
export function privacyNotice(config: Config): string {
  const masked =
    config.pipeline_profile === "hardened"
      ? "Credential-like values are masked before the text reaches the model or is stored."
      : "This server runs the benchmark profile: text is sent to the model unmasked.";
  const kept =
    config.retention.analysis_hours > 0
      ? `Results are kept for ${formatHours(config.retention.analysis_hours)}, or until you delete them.`
      : "Results are kept until you delete them.";
  return `Your log is uploaded to this LogChain server and sent to its model endpoint. ${masked} ${kept}`;
}
