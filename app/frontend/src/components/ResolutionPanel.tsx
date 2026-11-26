import { Suspense, lazy } from "react";
import type { Resolution } from "../api";
import { formatDateTime, plural } from "../lib/format";
import { useApp } from "../store";
import { Callout, CopyButton } from "./controls";
import { Icon } from "./Icon";

const SafeMarkdown = lazy(() => import("./SafeMarkdown"));

function Sources({ resolution }: { resolution: Resolution }) {
  if (resolution.sources.length === 0) {
    return <p className="hint">No documentation was retrieved for this incident.</p>;
  }
  return (
    <div className="table-scroll" role="region" aria-labelledby="sources-title" tabIndex={0}>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Document</th>
            <th scope="col">Passage</th>
            <th scope="col">Similarity</th>
            <th scope="col">Given to the model</th>
          </tr>
        </thead>
        <tbody>
          {resolution.sources.map((source) => (
            <tr key={`${source.doc_id}-${source.chunk}`}>
              <td className="table__wrap">{source.name}</td>
              <td>#{source.chunk + 1}</td>
              <td>{source.score.toFixed(2)}</td>
              <td>
                {source.used ? (
                  <span className="tag tag--ok">
                    <Icon name="check" /> Yes
                  </span>
                ) : (
                  <span className="tag">
                    <Icon name="x" /> No, below {resolution.similarity_threshold.toFixed(2)}
                  </span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ResolutionView({ resolution }: { resolution: Resolution }) {
  const used = resolution.sources.filter((source) => source.used).length;
  return (
    <section className="card" aria-labelledby="resolution-title">
      <div className="section-head">
        <div>
          <h2 id="resolution-title" className="card__title">
            Remediation steps
          </h2>
          <p className="hint">Generated {formatDateTime(resolution.created_at)}</p>
        </div>
        <CopyButton text={resolution.solution} label="Copy steps" />
      </div>

      <Callout tone="warning" title="Written by a language model: review before running anything">
        These steps were generated from the analysed log
        {resolution.grounded ? " and the documentation passages listed below" : ""}. They can be wrong, and text inside
        a log or a document can steer them. Read every command and check it against what you know before you run it.
      </Callout>

      <p>
        {resolution.grounded ? (
          <span className="tag tag--ok">Grounded in your documentation</span>
        ) : (
          <span className="tag tag--warn">Not grounded in documentation</span>
        )}
        <span className="hint">
          {resolution.grounded
            ? `${plural(used, "passage")} similar enough to this incident ${used === 1 ? "was" : "were"} given to the model.`
            : "No indexed passage was similar enough to this incident, so the model answered from the log alone."}
        </span>
      </p>

      {resolution.notes.length > 0 ? (
        <ul className="list list--notes">
          {resolution.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : null}

      <div>
        <span className="label">Root cause these steps address</span>
        <p className="cause">{resolution.root_cause || "—"}</p>
      </div>

      {/* Until the renderer has loaded, the same text is readable as-is. */}
      <Suspense fallback={<pre className="raw-text">{resolution.solution}</pre>}>
        <SafeMarkdown text={resolution.solution} />
      </Suspense>

      <section aria-labelledby="sources-title">
        <h3 id="sources-title" className="section-title">
          Documentation retrieved
        </h3>
        <Sources resolution={resolution} />
      </section>
    </section>
  );
}

/** Step 3: generate, stop, and read remediation for the analysis on screen. */
export function ResolutionPanel() {
  const current = useApp((state) => state.current);
  const docCount = useApp((state) => state.docs?.docs.filter((doc) => doc.status === "ready").length ?? 0);
  const resolvingId = useApp((state) => state.resolvingId);
  const resolveError = useApp((state) => state.resolveError);
  const resolveStopped = useApp((state) => state.resolveStopped);
  const resolve = useApp((state) => state.resolve);
  const stopResolving = useApp((state) => state.stopResolving);
  const setTab = useApp((state) => state.setTab);

  if (!current || current.status !== "completed") {
    return (
      <section className="card" aria-labelledby="resolve-empty-title">
        <h2 id="resolve-empty-title" className="card__title">
          Remediation
        </h2>
        <Callout tone="info">
          {current
            ? "The selected analysis has not completed, so there is nothing to resolve yet."
            : "Analyse a log first. Remediation steps are generated from a completed analysis."}
        </Callout>
        <div className="actions">
          <button type="button" className="button" onClick={() => setTab("log")}>
            Go to log analysis
          </button>
        </div>
      </section>
    );
  }

  const busyHere = resolvingId === current.analysis_id;
  const busyElsewhere = resolvingId !== null && !busyHere;

  return (
    <>
      <section className="card" aria-labelledby="resolve-title">
        <h2 id="resolve-title" className="card__title">
          Remediation for {current.file?.name ?? "this analysis"}
        </h2>
        <p className="hint">
          {docCount > 0
            ? `${plural(docCount, "document")} indexed. A passage is given to the model only if it is similar enough to this incident, and the result lists which ones were.`
            : "No documentation is indexed, so the steps will come from the model and the log alone."}{" "}
          <button type="button" className="button button--inline" onClick={() => setTab("docs")}>
            Manage documentation
          </button>
        </p>

        {busyHere ? (
          <>
            <progress className="progress" aria-label="Generating remediation steps" />
            <p className="job__status" role="status" aria-live="polite">
              Generating remediation steps…
            </p>
            <div className="actions">
              <button type="button" className="button" onClick={stopResolving}>
                <Icon name="stop" />
                Stop
              </button>
              <span className="hint">Stopping also cancels the model call on the server.</span>
            </div>
          </>
        ) : (
          <div className="actions">
            <button type="button" className="button button--primary" disabled={busyElsewhere} onClick={() => void resolve()}>
              {current.resolution ? "Generate again" : "Generate remediation steps"}
            </button>
            {busyElsewhere ? <span className="hint">Steps for another analysis are being generated.</span> : null}
          </div>
        )}

        {resolveStopped && !busyHere ? (
          <Callout tone="info" live>
            Stopped. The model call on the server was cancelled as well.
          </Callout>
        ) : null}
        {resolveError && !busyHere ? (
          <Callout tone="error" title="Remediation could not be generated" live>
            {resolveError}
          </Callout>
        ) : null}
      </section>

      {current.resolution ? <ResolutionView resolution={current.resolution} /> : null}
    </>
  );
}
