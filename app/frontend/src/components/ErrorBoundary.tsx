import { Component } from "react";
import type { ErrorInfo, ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

/**
 * Last line of defence: a rendering error shows a message instead of a
 * blank page.  Nothing about an analysis is lost by reloading; it lives on
 * the server.
 */
export class ErrorBoundary extends Component<Props, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("LogChain UI error:", error, info.componentStack);
  }

  override render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="splash" role="alert">
        <h1 className="card__title">The page hit an error</h1>
        <pre className="raw-text hint">{this.state.error.message}</pre>
        <p className="hint">Reloading is safe: your analyses and documents are kept on the server.</p>
        <div className="actions">
          <button type="button" className="button button--primary" onClick={() => window.location.reload()}>
            Reload
          </button>
          <button type="button" className="button" onClick={() => this.setState({ error: null })}>
            Dismiss
          </button>
        </div>
      </div>
    );
  }
}
