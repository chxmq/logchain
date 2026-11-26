import type { DragEvent, ReactNode } from "react";
import { useRef, useState } from "react";
import type { Severity } from "../api";
import { Icon, type IconName } from "./Icon";

/* --- severity ---------------------------------------------------------------- */

const SEVERITY_LOOK: Record<Severity, { icon: IconName; modifier: string }> = {
  Critical: { icon: "octagon", modifier: "critical" },
  High: { icon: "arrow-up", modifier: "high" },
  Medium: { icon: "minus", modifier: "medium" },
  Low: { icon: "arrow-down", modifier: "low" },
  Unknown: { icon: "help", modifier: "unknown" },
};

/** Severity as a shape and a word, never colour alone. */
export function SeverityBadge({ severity }: { severity: Severity | null }) {
  const value = severity ?? "Unknown";
  const look = SEVERITY_LOOK[value];
  return (
    <span className={`severity severity--${look.modifier}`}>
      <Icon name={look.icon} />
      <span className="visually-hidden">Severity: </span>
      {value}
    </span>
  );
}

/* --- callout ------------------------------------------------------------------- */

interface CalloutProps {
  tone: "error" | "warning" | "info";
  title?: string;
  children: ReactNode;
  /** Announce to assistive tech when it appears. */
  live?: boolean;
}

export function Callout({ tone, title, children, live = false }: CalloutProps) {
  return (
    <div className={`callout callout--${tone}`} role={live ? (tone === "error" ? "alert" : "status") : undefined}>
      <Icon name={tone === "info" ? "info" : "alert"} />
      <div>
        {title ? <p className="callout__title">{title}</p> : null}
        <div className="callout__body">{children}</div>
      </div>
    </div>
  );
}

/* --- confirmation ------------------------------------------------------------------ */

interface ConfirmButtonProps {
  label: string;
  /** What the second, committing click says. */
  confirmLabel: string;
  /** Accessible name when the visible label is terse (e.g. "Delete"). */
  describe?: string;
  onConfirm: () => void | Promise<void>;
}

/**
 * A destructive action in two steps, in the page itself: the first click
 * only reveals "really do it" and "keep" buttons.
 */
export function ConfirmButton({ label, confirmLabel, describe, onConfirm }: ConfirmButtonProps) {
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);

  if (!armed) {
    return (
      <button type="button" className="button button--danger" aria-label={describe} onClick={() => setArmed(true)}>
        <Icon name="trash" />
        {label}
      </button>
    );
  }
  const confirm = async () => {
    setBusy(true);
    try {
      await onConfirm();
    } finally {
      setBusy(false);
      setArmed(false);
    }
  };
  return (
    <span className="confirm" role="group" aria-label={describe ?? label}>
      <button type="button" className="button button--danger-solid" disabled={busy} onClick={() => void confirm()}>
        {busy ? "Deleting…" : confirmLabel}
      </button>
      <button type="button" className="button" disabled={busy} onClick={() => setArmed(false)}>
        Keep
      </button>
    </span>
  );
}

/* --- copy --------------------------------------------------------------------------- */

export function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const copy = async () => {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch {
      // No clipboard access (insecure origin, or permission denied).
    }
    setState(ok ? "copied" : "failed");
    window.setTimeout(() => setState("idle"), 2500);
  };
  return (
    <button type="button" className="button" onClick={() => void copy()}>
      <Icon name={state === "copied" ? "check" : "copy"} />
      <span aria-live="polite">
        {state === "copied" ? "Copied" : state === "failed" ? "Copy failed: select the text instead" : label}
      </span>
    </button>
  );
}

/* --- file drop ----------------------------------------------------------------------- */

interface DropzoneProps {
  id: string;
  /** Shown when nothing is chosen. */
  label: string;
  /** Shown in place of `label` once something is chosen. */
  chosen?: string;
  hint: string;
  multiple?: boolean;
  accept?: string;
  disabled?: boolean;
  onFiles: (files: File[]) => void;
}

/**
 * A drop target that is also an ordinary file input.  The input is hidden
 * visually but stays in the tab order, so the keyboard reaches it and
 * Space/Enter opens the file dialog; the surrounding box shows its focus.
 */
export function Dropzone({ id, label, chosen, hint, multiple = false, accept, disabled = false, onFiles }: DropzoneProps) {
  const [over, setOver] = useState(false);
  // dragenter/dragleave also fire for child elements; count them.
  const depth = useRef(0);

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    depth.current = 0;
    setOver(false);
    if (disabled) return;
    const files = Array.from(event.dataTransfer.files);
    if (files.length > 0) onFiles(multiple ? files : files.slice(0, 1));
  };

  return (
    <div
      className={`dropzone${over ? " dropzone--over" : ""}${disabled ? " dropzone--disabled" : ""}`}
      onDragEnter={(event) => {
        event.preventDefault();
        depth.current += 1;
        setOver(true);
      }}
      onDragOver={(event) => {
        event.preventDefault();
        event.dataTransfer.dropEffect = disabled ? "none" : "copy";
      }}
      onDragLeave={() => {
        depth.current = Math.max(0, depth.current - 1);
        if (depth.current === 0) setOver(false);
      }}
      onDrop={onDrop}
    >
      <input
        id={id}
        className="visually-hidden"
        type="file"
        multiple={multiple}
        accept={accept}
        disabled={disabled}
        onChange={(event) => {
          const files = Array.from(event.target.files ?? []);
          // Reset so choosing the same file again still fires a change.
          event.target.value = "";
          if (files.length > 0) onFiles(files);
        }}
      />
      <label htmlFor={id} className="dropzone__label">
        <Icon name="upload" />
        <span className="dropzone__title">{chosen ?? label}</span>
        <span className="dropzone__hint">{hint}</span>
      </label>
    </div>
  );
}
