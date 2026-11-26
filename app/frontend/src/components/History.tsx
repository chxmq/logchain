import type { AnalysisListItem, AnalysisStatus } from "../api";
import { formatBytes, formatDateTime } from "../lib/format";
import { useApp } from "../store";
import { Callout, ConfirmButton, SeverityBadge } from "./controls";

const STATUS: Record<AnalysisStatus, { label: string; tag: string }> = {
  queued: { label: "Queued", tag: "tag--warn" },
  running: { label: "Running", tag: "tag--warn" },
  completed: { label: "Completed", tag: "tag--ok" },
  failed: { label: "Failed", tag: "tag--bad" },
  cancelled: { label: "Cancelled", tag: "" },
};

function Row({ item, current }: { item: AnalysisListItem; current: boolean }) {
  const select = useApp((state) => state.select);
  const remove = useApp((state) => state.remove);
  const status = STATUS[item.status];
  const name = item.file?.name ?? "Untitled log";
  return (
    <li className={`history__item${current ? " history__item--current" : ""}`}>
      <div className="history__main">
        <span className="history__name">{name}</span>
        <span className="history__meta">
          <span className={`tag ${status.tag}`}>{status.label}</span>
          {item.status === "completed" ? <SeverityBadge severity={item.severity} /> : null}
          <span className="hint">
            {formatDateTime(item.created_at)}
            {item.file ? ` · ${formatBytes(item.file.bytes)}` : ""}
            {item.truncated ? " · windowed" : ""}
            {item.has_resolution ? " · has remediation" : ""}
          </span>
        </span>
        {item.root_cause ? <span className="hint">{item.root_cause}</span> : null}
        {item.error ? <span className="hint">{item.error.message}</span> : null}
      </div>
      <div className="actions">
        <button
          type="button"
          className="button"
          aria-current={current ? "true" : undefined}
          aria-label={`Open ${name}`}
          onClick={() => void select(item.analysis_id)}
        >
          {current ? "Shown" : "Open"}
        </button>
        <ConfirmButton
          label="Delete"
          confirmLabel="Delete it"
          describe={`Delete the analysis of ${name}`}
          onConfirm={() => remove(item.analysis_id)}
        />
      </div>
    </li>
  );
}

/** Earlier analyses, as the server holds them for this session or key. */
export function History() {
  const history = useApp((state) => state.history);
  const historyError = useApp((state) => state.historyError);
  const currentId = useApp((state) => state.current?.analysis_id ?? null);
  const refreshHistory = useApp((state) => state.refreshHistory);

  return (
    <section className="card" aria-labelledby="history-title">
      <div className="section-head">
        <h2 id="history-title" className="card__title">
          Earlier analyses
        </h2>
        <button type="button" className="button" onClick={() => void refreshHistory()}>
          Refresh
        </button>
      </div>
      {historyError ? (
        <Callout tone="error" live>
          {historyError}
        </Callout>
      ) : null}
      {history.length === 0 ? (
        <p className="hint">None yet. Analyses you run appear here and can be reopened until they expire.</p>
      ) : (
        <ul className="history">
          {history.map((item) => (
            <Row key={item.analysis_id} item={item} current={item.analysis_id === currentId} />
          ))}
        </ul>
      )}
    </section>
  );
}
