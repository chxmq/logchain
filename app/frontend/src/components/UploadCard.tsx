import type { FormEvent } from "react";
import { useState } from "react";
import type { WindowMode } from "../api";
import { formatBytes } from "../lib/format";
import { privacyNotice } from "../lib/labels";
import { textToFile, validateLogFile, validateLogText } from "../lib/validate";
import { useApp } from "../store";
import { Callout, Dropzone } from "./controls";

const WINDOW_CHOICES: { value: WindowMode; label: string }[] = [
  { value: "auto", label: "Automatic: around the first error, else the end" },
  { value: "head", label: "The start of the file" },
  { value: "tail", label: "The end of the file" },
];

/** Choose or paste a log and queue it for analysis. */
export function UploadCard() {
  const config = useApp((state) => state.config);
  const jobRunning = useApp((state) => state.active !== null);
  const submitting = useApp((state) => state.submitting);
  const submitError = useApp((state) => state.submitError);
  const submit = useApp((state) => state.submit);

  const [source, setSource] = useState<"file" | "text">("file");
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState("");
  const [windowMode, setWindowMode] = useState<WindowMode>("auto");
  const [problem, setProblem] = useState<string | null>(null);

  if (!config) return null;
  const limits = config.limits;

  const choose = (files: File[]) => {
    const candidate = files[0];
    if (!candidate) return;
    const issue = validateLogFile(candidate, limits);
    setProblem(issue);
    setFile(issue ? null : candidate);
  };

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    let payload: File;
    if (source === "file") {
      if (!file) {
        setProblem("Choose a log file first.");
        return;
      }
      payload = file;
    } else {
      const issue = validateLogText(text, limits);
      if (issue) {
        setProblem(issue);
        return;
      }
      payload = textToFile(text);
    }
    setProblem(null);
    if (await submit(payload, windowMode)) {
      setFile(null);
      setText("");
    }
  };

  const ready = source === "file" ? file !== null : text.trim().length > 0;

  return (
    <section className="card" aria-labelledby="upload-title">
      <h2 id="upload-title" className="card__title">
        Analyse a log
      </h2>
      <form onSubmit={(event) => void onSubmit(event)} noValidate>
        <fieldset className="segmented">
          <legend className="visually-hidden">Where the log comes from</legend>
          <label className="segmented__option">
            <input
              type="radio"
              name="log-source"
              checked={source === "file"}
              onChange={() => {
                setSource("file");
                setProblem(null);
              }}
            />
            <span>Upload a file</span>
          </label>
          <label className="segmented__option">
            <input
              type="radio"
              name="log-source"
              checked={source === "text"}
              onChange={() => {
                setSource("text");
                setProblem(null);
              }}
            />
            <span>Paste text</span>
          </label>
        </fieldset>

        {source === "file" ? (
          <Dropzone
            id="log-file"
            label="Drop a log file here, or choose one"
            chosen={file ? `${file.name} (${formatBytes(file.size)})` : undefined}
            hint={`Plain text or .gz, up to ${formatBytes(limits.max_upload_bytes)}`}
            onFiles={choose}
          />
        ) : (
          <div className="field">
            <label htmlFor="log-text">Log text</label>
            <textarea
              id="log-text"
              className="textarea"
              rows={10}
              spellCheck={false}
              value={text}
              placeholder="Paste log lines here"
              onChange={(event) => setText(event.target.value)}
            />
          </div>
        )}

        <details className="options">
          <summary>Options</summary>
          <div className="field">
            <label htmlFor="log-window">Which part of a long log to read</label>
            <select
              id="log-window"
              className="select"
              value={windowMode}
              onChange={(event) => setWindowMode(event.target.value as WindowMode)}
            >
              {WINDOW_CHOICES.map((choice) => (
                <option key={choice.value} value={choice.value}>
                  {choice.label}
                </option>
              ))}
            </select>
            <p className="hint">
              At most {limits.max_log_lines.toLocaleString()} log records are analysed per run. Longer logs are
              windowed, and the result says which lines were read.
            </p>
          </div>
        </details>

        {problem ? (
          <Callout tone="error" live>
            {problem}
          </Callout>
        ) : null}
        {submitError ? (
          <Callout tone="error" title="The log was not accepted" live>
            {submitError}
          </Callout>
        ) : null}

        <div className="actions">
          <button type="submit" className="button button--primary" disabled={!ready || submitting || jobRunning}>
            {submitting ? "Uploading…" : "Analyse log"}
          </button>
          {jobRunning ? <span className="hint">An analysis is already running.</span> : null}
        </div>
        <p className="hint">{privacyNotice(config)}</p>
      </form>
    </section>
  );
}
