import type { Analysis, AnalysisResult } from "../api";
import { downloadJson } from "../lib/download";
import { formatBytes, formatDateTime, formatDuration, plural } from "../lib/format";
import { modelStatusLabel, windowLabel } from "../lib/labels";
import { useApp } from "../store";
import { Callout, SeverityBadge } from "./controls";
import { Icon } from "./Icon";
import { Timeline } from "./Timeline";

function showEvent(seq: number): void {
  const row = document.getElementById(`event-${seq}`);
  if (!row) return;
  const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  row.scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
}

function RootCauses({ result }: { result: AnalysisResult }) {
  const rule = result.heuristic_root_cause;
  const { summary } = result;
  return (
    <div className="pair">
      <article className="panel" aria-labelledby="rule-cause-title">
        <h3 id="rule-cause-title" className="section-title">
          Rule-based root cause
        </h3>
        {rule ? (
          <>
            <p className="cause">{rule.message}</p>
            <p className="hint">
              Line {rule.line.toLocaleString()} · {rule.level}
              {rule.component ? ` · ${rule.component}` : ""}
              {rule.timestamp ? ` · ${rule.timestamp.slice(0, 19).replace("T", " ")}` : ""}
            </p>
            <p className="hint">Chosen by rule: {rule.rule}.</p>
            <button type="button" className="button button--inline" onClick={() => showEvent(rule.seq)}>
              Show in timeline (#{rule.seq})
            </button>
          </>
        ) : (
          <p className="hint">No events were available to choose from.</p>
        )}
      </article>
      <article className="panel" aria-labelledby="model-cause-title">
        <h3 id="model-cause-title" className="section-title">
          Model’s explanation
        </h3>
        {summary.status === "ok" && summary.root_cause ? (
          <>
            <p className="cause">{summary.root_cause}</p>
            <p className="hint">Written by the model from the events below. It is a reading of the log, not a verified fact.</p>
          </>
        ) : (
          <p className="hint">
            The model gave no explanation for this run{summary.detail ? ` (${summary.detail})` : ""}. The rule-based
            result stands on its own.
          </p>
        )}
      </article>
    </div>
  );
}

function Facts({ result }: { result: AnalysisResult }) {
  const { parse, input } = result;
  const facts: [string, string][] = [
    ["Events analysed", parse.events.toLocaleString()],
    ["Read by the model", parse.by_model.toLocaleString()],
    ["Read by rule", parse.by_rule.toLocaleString()],
    ["Kept as plain text", parse.verbatim.toLocaleString()],
    ["Model values discarded", parse.model_values_rejected.toLocaleString()],
    [
      "Model",
      `${modelStatusLabel(parse.llm_status)}${
        parse.failed_batches > 0 ? ` (${parse.failed_batches} of ${parse.batches} batches failed)` : ""
      }, ${plural(parse.model_calls, "call")}`,
    ],
    ["File", `${plural(input.total_lines, "line")}, ${input.encoding}${input.compressed ? ", gzip" : ""}`],
    ["Lines joined into records", input.folded_lines.toLocaleString()],
    ["Credentials masked", input.redactions.toLocaleString()],
    ["Pipeline profile", result.profile],
  ];
  const total = result.timings_ms.total;
  if (typeof total === "number") facts.push(["Time taken", formatDuration(total)]);
  return (
    <details className="options">
      <summary>How this result was produced</summary>
      <dl className="facts">
        {facts.map(([term, value]) => (
          <div key={term} className="facts__row">
            <dt>{term}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

/** A completed analysis: summary, both root causes, caveats, timeline. */
export function Results({ analysis }: { analysis: Analysis }) {
  const setTab = useApp((state) => state.setTab);
  const result = analysis.result;
  if (!result) return null;
  const { summary } = result;
  const modelOk = summary.status === "ok";

  return (
    <section className="card" aria-labelledby="results-title">
      <div className="section-head">
        <div>
          <h2 id="results-title" className="card__title">
            {analysis.file?.name ?? "Analysis"}
          </h2>
          <p className="hint">
            {analysis.file ? `${formatBytes(analysis.file.bytes)} · ` : ""}analysed {formatDateTime(analysis.created_at)} ·{" "}
            {windowLabel(result.window, result.input.total_lines)}
          </p>
        </div>
        <div className="actions">
          <button
            type="button"
            className="button"
            onClick={() => downloadJson(`logchain-${analysis.analysis_id}.json`, analysis)}
          >
            <Icon name="download" />
            Export JSON
          </button>
          <button type="button" className="button button--primary" onClick={() => setTab("resolve")}>
            {analysis.resolution ? "View resolution" : "Get remediation steps"}
          </button>
        </div>
      </div>

      {modelOk ? null : (
        <Callout tone="warning" title="Model summary unavailable: rule-based analysis only">
          {summary.detail || "The model did not return a usable summary."} Severity could not be assessed. The timeline
          and the rule-based root cause below do not depend on the model.
        </Callout>
      )}

      <div className="summary">
        <div className="summary__severity">
          <span className="label">Severity {modelOk ? "(model’s assessment)" : ""}</span>
          <SeverityBadge severity={summary.severity} />
        </div>
        <div>
          <span className="label">{modelOk ? "Summary (written by the model)" : "What the rules found"}</span>
          <ul className="list">
            {summary.points.map((point, index) => (
              <li key={`${index}-${point}`}>{point}</li>
            ))}
          </ul>
        </div>
      </div>

      <RootCauses result={result} />

      {result.notes.length > 0 ? (
        <section aria-labelledby="notes-title">
          <h3 id="notes-title" className="section-title">
            Things to know about this result
          </h3>
          <ul className="list list--notes">
            {result.notes.map((note) => (
              <li key={`${note.code}-${note.message}`} data-code={note.code}>
                {note.message}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <Facts result={result} />
      <Timeline events={result.timeline} rootSeq={result.heuristic_root_cause?.seq ?? null} />
    </section>
  );
}
