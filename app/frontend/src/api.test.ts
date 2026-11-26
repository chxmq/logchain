import { describe, expect, it, vi } from "vitest";
import {
  ApiError, getAnalysis, listAnalyses, onUnauthorized, parseRetryAfter, pollAnalysis, setApiKey,
} from "./api";
import { analysis, CONFIG, json, mockFetch } from "./test/fixtures";

describe("session credentials", () => {
  it("mints a session once, sends it as a bearer token, and reuses it", async () => {
    const calls = mockFetch(({ method, path }) => {
      if (path === "/api/config") return json(CONFIG);
      if (method === "POST" && path === "/api/session") return json({ token: "tok-1", expires_at: "2999-01-01T00:00:00Z" }, 201);
      return json({ analyses: [] });
    });
    await Promise.all([listAnalyses(), listAnalyses()]);
    await listAnalyses();
    expect(calls.filter((c) => c.path === "/api/session")).toHaveLength(1);
    const reads = calls.filter((c) => c.path === "/api/analyses");
    expect(reads).toHaveLength(3);
    expect(reads.every((c) => c.headers.authorization === "Bearer tok-1")).toBe(true);
    expect(calls.every((c) => !("x-api-key" in c.headers))).toBe(true);
  });

  it("replaces a session the server no longer accepts, and retries exactly once", async () => {
    let minted = 0;
    const calls = mockFetch(({ method, path, headers }) => {
      if (path === "/api/config") return json(CONFIG);
      if (method === "POST" && path === "/api/session") {
        minted += 1;
        return json({ token: `tok-${minted}`, expires_at: "2999-01-01T00:00:00Z" }, 201);
      }
      if (headers.authorization === "Bearer tok-1") return json({ detail: "expired", code: "session_required" }, 401);
      return json({ analyses: [] });
    });
    await expect(listAnalyses()).resolves.toEqual([]);
    expect(minted).toBe(2);
    expect(calls.filter((c) => c.path === "/api/analyses").map((c) => c.headers.authorization)).toEqual([
      "Bearer tok-1",
      "Bearer tok-2",
    ]);
  });

  it("does not loop when a fresh session is rejected too", async () => {
    const calls = mockFetch(({ method, path }) => {
      if (path === "/api/config") return json(CONFIG);
      if (method === "POST") return json({ token: "t", expires_at: "2999-01-01T00:00:00Z" }, 201);
      return json({ detail: "no", code: "session_required" }, 401);
    });
    await expect(listAnalyses()).rejects.toMatchObject({ status: 401, code: "session_required" });
    expect(calls.filter((c) => c.path === "/api/analyses")).toHaveLength(2);
  });
});

describe("access-key credentials", () => {
  const keyConfig = { ...CONFIG, auth_mode: "key" as const };

  it("asks for a key before sending anything when none is held", async () => {
    const problems: string[] = [];
    onUnauthorized((problem) => problems.push(problem));
    const calls = mockFetch(() => json(keyConfig));
    await expect(listAnalyses()).rejects.toMatchObject({ code: "key_required" });
    expect(problems).toEqual(["missing"]);
    expect(calls.map((c) => c.path)).toEqual(["/api/config"]);
  });

  it("sends the key as a header and forgets it when the server rejects it", async () => {
    const problems: string[] = [];
    onUnauthorized((problem) => problems.push(problem));
    setApiKey("k".repeat(40), true);
    const calls = mockFetch(({ path }) =>
      path === "/api/config" ? json(keyConfig) : json({ detail: "bad key", code: "unauthorized" }, 401),
    );
    await expect(listAnalyses()).rejects.toMatchObject({ status: 401 });
    expect(calls[1]?.headers["x-api-key"]).toBe("k".repeat(40));
    expect(calls[1]?.headers.authorization).toBeUndefined();
    expect(problems).toEqual(["rejected"]);
    expect(window.localStorage.getItem("logchain.api-key")).toBeNull();
    expect(window.sessionStorage.getItem("logchain.api-key")).toBeNull();
  });
});

describe("errors", () => {
  function serve(response: () => Response | Promise<Response>) {
    mockFetch(({ method, path }) => {
      if (path === "/api/config") return json(CONFIG);
      if (method === "POST") return json({ token: "t", expires_at: "2999-01-01T00:00:00Z" }, 201);
      return response();
    });
  }

  it("carries the server's code, detail and Retry-After", async () => {
    serve(() => json({ detail: "Too many requests", code: "rate_limited" }, 429, { "Retry-After": "7" }));
    const error = await listAnalyses().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 429, code: "rate_limited", detail: "Too many requests", retryAfter: 7 });
  });

  it("copes with a proxy's HTML error page", async () => {
    serve(() => new Response("<html>Bad gateway</html>", { status: 502 }));
    await expect(listAnalyses()).rejects.toMatchObject({ status: 502, code: "http_502" });
  });

  it("reports an unreachable server distinctly", async () => {
    serve(() => Promise.reject(new TypeError("Failed to fetch")));
    await expect(listAnalyses()).rejects.toMatchObject({ status: 0, code: "network" });
  });

  it("parses Retry-After in both forms", () => {
    expect(parseRetryAfter("12")).toBe(12);
    expect(parseRetryAfter(null)).toBeNull();
    expect(parseRetryAfter("soon")).toBeNull();
    const inTenSeconds = new Date(Date.now() + 10_000).toUTCString();
    expect(parseRetryAfter(inTenSeconds)).toBeGreaterThanOrEqual(9);
  });
});

describe("polling", () => {
  function serveSequence(statuses: Response[]) {
    let index = 0;
    return mockFetch(({ method, path }) => {
      if (path === "/api/config") return json(CONFIG);
      if (method === "POST") return json({ token: "t", expires_at: "2999-01-01T00:00:00Z" }, 201);
      const response = statuses[Math.min(index, statuses.length - 1)];
      index += 1;
      return response ?? json({}, 500);
    });
  }

  it("stops as soon as the analysis reaches a terminal status", async () => {
    const calls = serveSequence([
      json(analysis("a", { status: "running" })),
      json(analysis("a", { status: "running" })),
      json(analysis("a", { status: "completed" })),
      json(analysis("a", { status: "running" })),
    ]);
    const updates: string[] = [];
    const final = await pollAnalysis("a", {
      intervalMs: 1,
      signal: new AbortController().signal,
      onUpdate: (a) => updates.push(a.status),
    });
    expect(final.status).toBe("completed");
    expect(updates).toEqual(["running", "running", "completed"]);
    expect(calls.filter((c) => c.path === "/api/analyses/a")).toHaveLength(3);
  });

  it("waits out a rate limit, then carries on", async () => {
    serveSequence([
      json({ detail: "slow down", code: "rate_limited" }, 429, { "Retry-After": "0" }),
      json(analysis("a", { status: "failed" })),
    ]);
    const final = await pollAnalysis("a", { intervalMs: 1, signal: new AbortController().signal, onUpdate: () => {} });
    expect(final.status).toBe("failed");
  });

  it("gives up at once when the analysis is gone", async () => {
    const calls = serveSequence([json({ detail: "No such analysis", code: "not_found" }, 404)]);
    await expect(
      pollAnalysis("a", { intervalMs: 1, signal: new AbortController().signal, onUpdate: () => {} }),
    ).rejects.toMatchObject({ status: 404 });
    expect(calls.filter((c) => c.path === "/api/analyses/a")).toHaveLength(1);
  });

  it("stops when aborted", async () => {
    serveSequence([json(analysis("a", { status: "running" }))]);
    const controller = new AbortController();
    const onUpdate = vi.fn(() => controller.abort());
    await expect(pollAnalysis("a", { intervalMs: 50, signal: controller.signal, onUpdate })).rejects.toMatchObject({
      name: "AbortError",
    });
    expect(onUpdate).toHaveBeenCalledTimes(1);
  });

  it("escapes ids in the path", async () => {
    const calls = serveSequence([json(analysis("x"))]);
    await getAnalysis("../../api/data");
    expect(calls.at(-1)?.path).toBe("/api/analyses/..%2F..%2Fapi%2Fdata");
  });
});
