import type { Analysis } from "../api";
import { formatDuration } from "../lib/format";
import { phaseLabel } from "../lib/labels";
import { useElapsed } from "../lib/useElapsed";
import { useApp } from "../store";
import { Callout } from "./controls";

function JobProgress({ job, skewMs, shown }: { job: Analysis; skewMs: number; shown: boolean }) {
  const cancel = useApp((state) => state.cancel);
  const select = useApp((state) => state.select);
  const elapsed = useElapsed(job.created_at, skewMs);
  const progress = job.progress;
  const measurable = job.phase === "parsing" && progress !== null && progress.total > 0;
  const label = phaseLabel(job);

  return (
    <section className="card card--accent" aria-labelledby="job-title">
      <h2 id="job-title" className="card__title">
        Analysing {job.file?.name ?? "log"}
      </h2>
      {measurable ? (
        <progress className="progress" max={progress.total} value={Math.min(progress.done, progress.total)} aria-label={label} />
      ) : (
        <progress className="progress" aria-label={label} />
      )}
      {/* The phase is announced when it changes; the ticking clock is not. */}
      <p className="job__status">
        <span role="status" aria-live="polite">
          {label}
        </span>
        <span aria-hidden="true"> · </span>
        <span>{formatDuration(elapsed)} elapsed</span>
      </p>
      <div className="actions">
        <button type="button" className="button" onClick={() => void cancel()}>
          Cancel analysis
        </button>
        {shown ? null : (
          <button type="button" className="button" onClick={() => void select(job.analysis_id)}>
            Show this analysis
          </button>
        )}
      </div>
    </section>
  );
}

/** Progress of the analysis being followed, wherever the user has navigated. */
export function ActiveJob() {
  const active = useApp((state) => state.active);
  const skewMs = useApp((state) => state.clockSkewMs);
  const shown = useApp((state) => state.current?.analysis_id === state.active?.analysis_id);
  const followError = useApp((state) => state.followError);
  const resume = useApp((state) => state.resume);

  return (
    <>
      {followError ? (
        <Callout tone="warning" live>
          {followError}{" "}
          <button type="button" className="button button--inline" onClick={() => void resume()}>
            Check again
          </button>
        </Callout>
      ) : null}
      {active ? <JobProgress key={active.analysis_id} job={active} skewMs={skewMs} shown={shown} /> : null}
    </>
  );
}
