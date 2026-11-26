import type { FormEvent } from "react";
import { useState } from "react";
import type { DocUploadResult } from "../api";
import { formatBytes, formatDateTime, formatHours, plural } from "../lib/format";
import { validateDocs } from "../lib/validate";
import { useApp } from "../store";
import { Callout, ConfirmButton, Dropzone } from "./controls";

function Outcome({ outcome }: { outcome: DocUploadResult }) {
  const { indexed, skipped, rejected } = outcome;
  return (
    <div role="status" aria-live="polite">
      <span className="label">Result of the last upload</span>
      <ul className="list list--plain">
        {indexed.map((doc) => (
          <li key={`indexed-${doc.doc_id}`}>
            <span className="tag tag--ok">Indexed</span>
            {doc.name} ({plural(doc.chunks, "passage")})
          </li>
        ))}
        {skipped.map((doc) => (
          <li key={`skipped-${doc.name}-${doc.reason}`}>
            <span className="tag">Skipped</span>
            {doc.name}: {doc.reason}
          </li>
        ))}
        {rejected.map((doc) => (
          <li key={`rejected-${doc.name}-${doc.reason}`}>
            <span className="tag tag--bad">Rejected</span>
            {doc.name}: {doc.reason}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Step 2: the caller's own documentation, as the server holds it. */
export function DocsPanel() {
  const config = useApp((state) => state.config);
  const docs = useApp((state) => state.docs);
  const docsError = useApp((state) => state.docsError);
  const docsBusy = useApp((state) => state.docsBusy);
  const docsOutcome = useApp((state) => state.docsOutcome);
  const uploadDocs = useApp((state) => state.uploadDocs);
  const removeDoc = useApp((state) => state.removeDoc);
  const refreshDocs = useApp((state) => state.refreshDocs);

  const [files, setFiles] = useState<File[]>([]);
  const [problem, setProblem] = useState<string | null>(null);

  if (!config) return null;
  const limits = config.limits;
  const retention = config.retention.doc_hours;

  const choose = (chosen: File[]) => {
    const issue = validateDocs(chosen, limits);
    setProblem(issue);
    setFiles(issue ? [] : chosen);
  };

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const issue = validateDocs(files, limits);
    if (issue) {
      setProblem(issue);
      return;
    }
    setProblem(null);
    if (await uploadDocs(files)) setFiles([]);
  };

  return (
    <>
      <section className="card" aria-labelledby="docs-upload-title">
        <h2 id="docs-upload-title" className="card__title">
          Add documentation
        </h2>
        <p className="hint">
          Runbooks, incident guides and service notes. They are visible only to you, used only for your own remediation
          requests, and {retention > 0 ? `kept for ${formatHours(retention)} or until you delete them` : "kept until you delete them"}.
        </p>
        <form onSubmit={(event) => void onSubmit(event)} noValidate>
          <Dropzone
            id="doc-files"
            multiple
            accept={limits.doc_extensions.join(",")}
            disabled={docsBusy}
            label="Drop documentation files here, or choose them"
            chosen={files.length > 0 ? `${plural(files.length, "file")} selected` : undefined}
            hint={`${limits.doc_extensions.join(", ")} · up to ${limits.max_doc_files} files, ${formatBytes(limits.max_doc_bytes)} each`}
            onFiles={choose}
          />
          {files.length > 0 ? (
            <ul className="list list--plain hint">
              {files.map((file) => (
                <li key={`${file.name}-${file.size}`}>
                  {file.name} ({formatBytes(file.size)})
                </li>
              ))}
            </ul>
          ) : null}
          {problem ? (
            <Callout tone="error" live>
              {problem}
            </Callout>
          ) : null}
          {docsError ? (
            <Callout tone="error" title="Documentation request failed" live>
              {docsError}
            </Callout>
          ) : null}
          <div className="actions">
            <button type="submit" className="button button--primary" disabled={files.length === 0 || docsBusy}>
              {docsBusy ? "Indexing…" : "Index documentation"}
            </button>
            {docsBusy ? <progress className="progress" aria-label="Indexing documentation" /> : null}
          </div>
        </form>
        {docsOutcome ? <Outcome outcome={docsOutcome} /> : null}
      </section>

      <section className="card" aria-labelledby="docs-list-title">
        <div className="section-head">
          <div>
            <h2 id="docs-list-title" className="card__title">
              Indexed documentation
            </h2>
            {docs ? (
              <p className="hint">
                {docs.usage.docs.toLocaleString()} of {docs.usage.max_docs.toLocaleString()} documents ·{" "}
                {docs.usage.chunks.toLocaleString()} of {docs.usage.max_chunks.toLocaleString()} passages
              </p>
            ) : null}
          </div>
          <button type="button" className="button" onClick={() => void refreshDocs()}>
            Refresh
          </button>
        </div>
        {!docs ? (
          <p className="hint">Loading…</p>
        ) : docs.docs.length === 0 ? (
          <p className="hint">
            Nothing indexed yet. Remediation still works without documentation; it is then based on the log alone.
          </p>
        ) : (
          <div className="table-scroll" role="region" aria-labelledby="docs-list-title" tabIndex={0}>
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Document</th>
                  <th scope="col">Size</th>
                  <th scope="col">Passages</th>
                  <th scope="col">Status</th>
                  <th scope="col">Added</th>
                  <th scope="col">Expires</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {docs.docs.map((doc) => (
                  <tr key={doc.doc_id}>
                    <td className="table__wrap">{doc.name}</td>
                    <td>{formatBytes(doc.bytes)}</td>
                    <td>{doc.chunks}</td>
                    <td>
                      <span className={`tag ${doc.status === "ready" ? "tag--ok" : "tag--warn"}`}>
                        {doc.status === "ready" ? "Ready" : "Indexing"}
                      </span>
                    </td>
                    <td>{formatDateTime(doc.created_at)}</td>
                    <td>{doc.expires_at ? formatDateTime(doc.expires_at) : "Never"}</td>
                    <td>
                      <ConfirmButton
                        label="Delete"
                        confirmLabel="Delete it"
                        describe={`Delete ${doc.name}`}
                        onConfirm={() => removeDoc(doc.doc_id)}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
