import { useEffect, useState } from "react";
import { formatHours } from "./lib/format";
import { useApp, type TabId } from "./store";
import { ActiveJob } from "./components/ActiveJob";
import { Callout, ConfirmButton } from "./components/controls";
import { DocsPanel } from "./components/DocsPanel";
import { History } from "./components/History";
import { KeyGate } from "./components/KeyGate";
import { ResolutionPanel } from "./components/ResolutionPanel";
import { Results } from "./components/Results";
import { Tabs, type TabDefinition } from "./components/Tabs";
import { UploadCard } from "./components/UploadCard";

const HEALTH_INTERVAL_MS = 30_000;

const HEALTH_TEXT = {
  unknown: "Checking server…",
  online: "Server online",
  degraded: "Server degraded",
  unreachable: "Server unreachable",
} as const;

function HealthStatus() {
  const health = useApp((state) => state.health);
  return (
    <span className={`status status--${health.state}`} role="status" aria-live="polite">
      <span className="status__dot" aria-hidden="true" />
      <span>
        {HEALTH_TEXT[health.state]}
        {health.detail ? `: ${health.detail}` : ""}
      </span>
    </span>
  );
}

type StepState = "todo" | "active" | "done";

function Steps() {
  const analysed = useApp((state) => state.current?.status === "completed");
  const running = useApp((state) => state.active !== null);
  const docsReady = useApp((state) => (state.docs?.docs.some((doc) => doc.status === "ready") ?? false));
  const docsBusy = useApp((state) => state.docsBusy);
  const resolved = useApp((state) => Boolean(state.current?.resolution));
  const resolving = useApp((state) => state.resolvingId !== null);

  const steps: { title: string; detail: string; state: StepState }[] = [
    {
      title: "Analyse a log",
      detail: running ? "in progress" : analysed ? "result on screen" : "upload or paste",
      state: running ? "active" : analysed ? "done" : "todo",
    },
    {
      title: "Add documentation",
      detail: docsBusy ? "indexing" : docsReady ? "indexed" : "optional",
      state: docsBusy ? "active" : docsReady ? "done" : "todo",
    },
    {
      title: "Get remediation",
      detail: resolving ? "generating" : resolved ? "steps ready" : analysed ? "ready to generate" : "needs step 1",
      state: resolving ? "active" : resolved ? "done" : "todo",
    },
  ];

  return (
    <ol className="steps" aria-label="Progress">
      {steps.map((step, index) => (
        <li key={step.title} className={`steps__item steps__item--${step.state}`}>
          <span className="steps__mark" aria-hidden="true">
            {step.state === "done" ? "✓" : step.state === "active" ? "…" : index + 1}
          </span>
          <span>
            <span className="steps__title">{step.title}</span>
            <span className="visually-hidden">: </span>
            {step.detail}
            <span className="visually-hidden">
              {step.state === "done" ? " (done)" : step.state === "active" ? " (in progress)" : ""}
            </span>
          </span>
        </li>
      ))}
    </ol>
  );
}

function LogTab() {
  const current = useApp((state) => state.current);
  const currentLoading = useApp((state) => state.currentLoading);
  const currentError = useApp((state) => state.currentError);
  const activeId = useApp((state) => state.active?.analysis_id ?? null);
  return (
    <>
      <UploadCard />
      <ActiveJob />
      {currentError ? (
        <Callout tone="error" live>
          {currentError}
        </Callout>
      ) : null}
      {currentLoading ? <p className="hint">Loading the analysis…</p> : null}
      {current?.status === "completed" ? <Results analysis={current} /> : null}
      {current && (current.status === "failed" || current.status === "cancelled") ? (
        <Callout tone={current.status === "failed" ? "error" : "info"} title={`${current.file?.name ?? "Analysis"}: ${current.status}`}>
          {current.error?.message ?? "The analysis was cancelled before it finished."}
        </Callout>
      ) : null}
      {current && !["completed", "failed", "cancelled"].includes(current.status) && current.analysis_id !== activeId ? (
        <p className="hint">This analysis is still running.</p>
      ) : null}
      <History />
    </>
  );
}

function Footer() {
  const config = useApp((state) => state.config);
  const needsKey = useApp((state) => state.needsKey);
  const eraseAll = useApp((state) => state.eraseAll);
  const forgetKey = useApp((state) => state.forgetKey);
  const [erased, setErased] = useState<string | null>(null);
  const [eraseError, setEraseError] = useState<string | null>(null);
  if (!config) return null;

  const erase = async () => {
    setEraseError(null);
    try {
      const deleted = await eraseAll();
      setErased(`Deleted ${deleted.analyses} analyses and ${deleted.docs} documents.`);
    } catch (error) {
      setEraseError(error instanceof Error ? error.message : "Deletion failed");
    }
  };

  const retention = config.retention.analysis_hours;
  return (
    <footer className="footer">
      <p>
        LogChain {config.version} · {config.auth_mode === "key" ? "private server (access key)" : "anonymous session"} ·{" "}
        {config.pipeline_profile} pipeline · results kept{" "}
        {retention > 0 ? `for ${formatHours(retention)}` : "until deleted"}
      </p>
      {needsKey ? null : (
        <div className="actions">
          <ConfirmButton
            label="Delete all my data"
            confirmLabel="Delete every analysis and document"
            onConfirm={erase}
          />
          {config.auth_mode === "key" ? (
            <button type="button" className="button" onClick={forgetKey}>
              Forget access key
            </button>
          ) : null}
        </div>
      )}
      {erased ? <p role="status">{erased}</p> : null}
      {eraseError ? (
        <Callout tone="error" live>
          {eraseError}
        </Callout>
      ) : null}
    </footer>
  );
}

export default function App() {
  const boot = useApp((state) => state.boot);
  const bootError = useApp((state) => state.bootError);
  const needsKey = useApp((state) => state.needsKey);
  const tab = useApp((state) => state.tab);
  const setTab = useApp((state) => state.setTab);
  const start = useApp((state) => state.start);
  const checkHealth = useApp((state) => state.checkHealth);

  useEffect(() => {
    void start();
  }, [start]);

  useEffect(() => {
    void checkHealth();
    const timer = window.setInterval(() => void checkHealth(), HEALTH_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [checkHealth]);

  // A file dropped anywhere but a drop target must not make the browser
  // navigate away from the page (and lose whatever is in progress).
  useEffect(() => {
    const block = (event: DragEvent) => {
      if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
    };
    window.addEventListener("dragover", block);
    window.addEventListener("drop", block);
    return () => {
      window.removeEventListener("dragover", block);
      window.removeEventListener("drop", block);
    };
  }, []);

  const tabs: TabDefinition<TabId>[] = [
    { id: "log", label: "1. Log analysis", panel: <LogTab /> },
    { id: "docs", label: "2. Documentation", panel: <DocsPanel /> },
    { id: "resolve", label: "3. Remediation", panel: <ResolutionPanel /> },
  ];

  return (
    <div className="app">
      <header className="header">
        <div>
          <h1 className="brand">LogChain</h1>
          <p className="brand__tagline">Root-cause analysis for log files, with the evidence shown</p>
        </div>
        <div className="header__side">
          <HealthStatus />
        </div>
      </header>

      <main className="tabs">
        {boot === "loading" || boot === "idle" ? (
          <div className="splash" role="status">
            <progress className="progress" aria-label="Connecting to the server" />
            <p>Connecting to the server…</p>
          </div>
        ) : boot === "error" ? (
          <Callout tone="error" title="Cannot reach the LogChain server" live>
            {bootError}{" "}
            <button type="button" className="button button--inline" onClick={() => window.location.reload()}>
              Try again
            </button>
          </Callout>
        ) : needsKey ? (
          <KeyGate />
        ) : (
          <>
            <Steps />
            <Tabs label="LogChain steps" tabs={tabs} active={tab} onChange={setTab} />
          </>
        )}
      </main>

      <Footer />
    </div>
  );
}
