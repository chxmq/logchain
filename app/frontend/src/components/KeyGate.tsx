import type { FormEvent } from "react";
import { useState } from "react";
import { useApp } from "../store";
import { Callout } from "./controls";

/** Shown when the server is private and we hold no accepted key. */
export function KeyGate() {
  const keyError = useApp((state) => state.keyError);
  const submitKey = useApp((state) => state.submitKey);
  const [key, setKey] = useState("");
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!key.trim()) return;
    setBusy(true);
    const accepted = await submitKey(key, remember);
    setBusy(false);
    if (accepted) setKey("");
  };

  return (
    <section className="card" aria-labelledby="key-title">
      <h2 id="key-title" className="card__title">
        Access key required
      </h2>
      <p className="hint">
        This LogChain server is private. Enter the access key you were given. It is sent with each request and kept only
        in this browser.
      </p>
      <form onSubmit={(event) => void onSubmit(event)}>
        <div className="field">
          <label htmlFor="api-key">Access key</label>
          <input
            id="api-key"
            className="input"
            type="password"
            autoComplete="current-password"
            spellCheck={false}
            value={key}
            onChange={(event) => setKey(event.target.value)}
          />
        </div>
        <label className="check">
          <input type="checkbox" checked={remember} onChange={(event) => setRemember(event.target.checked)} />
          <span>Remember on this device (otherwise only until this tab closes)</span>
        </label>
        {keyError ? (
          <Callout tone="error" live>
            {keyError}
          </Callout>
        ) : null}
        <div className="actions">
          <button type="submit" className="button button--primary" disabled={busy || !key.trim()}>
            {busy ? "Checking…" : "Continue"}
          </button>
        </div>
      </form>
    </section>
  );
}
