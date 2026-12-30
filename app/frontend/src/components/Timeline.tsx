import { memo, useMemo, useState } from "react";
import type { TimelineEvent } from "../api";
import { timeHint } from "../lib/labels";

interface TimelineProps {
  events: TimelineEvent[];
  /** seq of the rule-based root-cause candidate, if any. */
  rootSeq: number | null;
}

function clock(event: TimelineEvent, showDate: boolean): string {
  if (!event.timestamp) return "—";
  // The ISO string as the server normalised it; no local-timezone shifting.
  // A time-only line's date is a placeholder, so it is never shown (as in the server's summary).
  return showDate && event.ts_quality !== "time_only"
    ? event.timestamp.slice(0, 19).replace("T", " ")
    : event.timestamp.slice(11, 19);
}

/**
 * Every analysed event in time order, each pointing back at its line in the
 * uploaded file.  Plain table rows: a few hundred of them cost nothing, and
 * the table is memoised so polling elsewhere never re-renders it.
 */
export const Timeline = memo(function Timeline({ events, rootSeq }: TimelineProps) {
  const [errorsOnly, setErrorsOnly] = useState(false);
  const rows = useMemo(() => (errorsOnly ? events.filter((event) => event.candidate) : events), [events, errorsOnly]);
  const showDate = useMemo(
    () =>
      new Set(
        events.filter((event) => event.timestamp && event.ts_quality !== "time_only").map((event) => event.timestamp?.slice(0, 10)),
      ).size > 1,
    [events],
  );
  const errorCount = useMemo(() => events.filter((event) => event.candidate).length, [events]);

  return (
    <section aria-labelledby="timeline-title">
      <div className="section-head">
        <h3 id="timeline-title" className="section-title">
          Timeline
        </h3>
        <label className="check">
          <input type="checkbox" checked={errorsOnly} onChange={(event) => setErrorsOnly(event.target.checked)} />
          <span>Errors only ({errorCount.toLocaleString()})</span>
        </label>
      </div>
      <p className="hint" role="status">
        Showing {rows.length.toLocaleString()} of {events.length.toLocaleString()} events. “Line” is the line in your
        file.
      </p>
      <div className="table-scroll" role="region" aria-labelledby="timeline-title" tabIndex={0}>
        <table className="table timeline">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Line</th>
              <th scope="col">Time</th>
              <th scope="col">Level</th>
              <th scope="col">Component</th>
              <th scope="col">Message</th>
              <th scope="col">Follows</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((event) => {
              const isRoot = event.seq === rootSeq;
              const hint = timeHint(event.ts_quality);
              return (
                <tr
                  key={event.seq}
                  id={`event-${event.seq}`}
                  className={isRoot ? "timeline__row--root" : event.candidate ? "timeline__row--error" : undefined}
                >
                  <td>{event.seq}</td>
                  <td>{event.line.toLocaleString()}</td>
                  <td className="timeline__time">
                    {clock(event, showDate)}
                    {hint ? (
                      <span className="timeline__hint" title={hint}>
                        {" "}
                        ≈<span className="visually-hidden"> ({hint})</span>
                      </span>
                    ) : null}
                  </td>
                  <td className={event.candidate ? "timeline__level--error" : undefined}>{event.level}</td>
                  <td>{event.component || "—"}</td>
                  <td className="timeline__message">
                    {isRoot ? <span className="tag tag--root">Rule-based root cause</span> : null}
                    {event.message}
                  </td>
                  <td>{event.parents.length > 0 ? event.parents.map((seq) => `#${seq}`).join(", ") : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {rows.length === 0 ? <p className="hint">No error-level events in the analysed lines.</p> : null}
    </section>
  );
});
