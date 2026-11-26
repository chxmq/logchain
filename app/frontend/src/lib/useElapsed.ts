import { useEffect, useState } from "react";

/**
 * Milliseconds since `sinceIso`, ticking once a second while mounted.
 * `skewMs` is this clock minus the server's, so the count starts from what
 * the server measured rather than from a possibly wrong local clock.
 */
export function useElapsed(sinceIso: string | null, skewMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!sinceIso) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [sinceIso]);
  if (!sinceIso) return 0;
  const started = Date.parse(sinceIso);
  return Number.isNaN(started) ? 0 : Math.max(0, now - skewMs - started);
}
