import { describe, expect, it } from "vitest";
import type { Health } from "../api";
import { CONFIG, analysis } from "../test/fixtures";
import { formatBytes, formatDuration, formatHours } from "./format";
import { healthView, phaseLabel, privacyNotice, windowLabel } from "./labels";
import { validateDocs, validateLogFile, validateLogText } from "./validate";

function file(name: string, bytes: number): File {
  return new File(["x".repeat(bytes)], name);
}

describe("validation", () => {
  it("checks log files against the server's limits", () => {
    expect(validateLogFile(file("a.log", 0), CONFIG.limits)).toMatch(/empty/);
    expect(validateLogFile(file("a.log", 2000), CONFIG.limits)).toMatch(/limit is 1.0 KB/);
    expect(validateLogFile(file("a.log.gz", 100), CONFIG.limits)).toBeNull();
    expect(validateLogText("   ", CONFIG.limits)).toMatch(/Paste/);
    expect(validateLogText("é".repeat(600), CONFIG.limits)).toMatch(/limit/); // bytes, not characters
  });

  it("checks documentation uploads", () => {
    expect(validateDocs([], CONFIG.limits)).toMatch(/at least one/);
    expect(validateDocs([file("a.md", 1), file("b.md", 1), file("c.md", 1)], CONFIG.limits)).toMatch(/at most 2/);
    expect(validateDocs([file("a.pdf", 1)], CONFIG.limits)).toMatch(/not a supported type/);
    expect(validateDocs([file("A.MD", 1)], CONFIG.limits)).toBeNull();
    expect(validateDocs([file("a.md", 600)], CONFIG.limits)).toMatch(/per-file limit/);
    expect(validateDocs([file("a.md", 500), file("b.txt", 400)], CONFIG.limits)).toMatch(/total/);
  });
});

describe("wording", () => {
  it("formats sizes, durations and retention", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
    expect(formatDuration(187_000)).toBe("3m 07s");
    expect(formatHours(72)).toBe("3 days");
    expect(formatHours(5)).toBe("5 hours");
  });

  it("describes phases and windows", () => {
    expect(phaseLabel(analysis("a", { status: "running", phase: "parsing", progress: { done: 2, total: 5 } }))).toBe(
      "Parsing lines (batch 2 of 5)",
    );
    expect(phaseLabel(analysis("a", { status: "queued", phase: "queued" }))).toBe("Queued");
    expect(
      windowLabel(
        { strategy: "around_first_error", first_line: 200, last_line: 700, records_total: 900, records_analysed: 500, truncated: true, anchor_line: 301 },
        1000,
      ),
    ).toBe("Analysed lines 200–700 of 1,000: a window around the first error (line 301)");
  });

  it("reports health from what the server says, never more", () => {
    const base: Health = { status: "ok", version: "x", services: { database: "ok", model: "unknown" }, jobs: { running: 0, queued: 0 } };
    expect(healthView(base)).toEqual({ state: "online", detail: "model not used yet" });
    expect(healthView({ ...base, status: "degraded", services: { database: "unavailable", model: "failing" } })).toEqual({
      state: "degraded",
      detail: "database unavailable, model endpoint failing",
    });
  });

  it("describes what happens to an upload, from the server's configuration", () => {
    expect(privacyNotice(CONFIG)).toMatch(/masked/);
    expect(privacyNotice({ ...CONFIG, pipeline_profile: "benchmark" })).toMatch(/unmasked/);
    expect(privacyNotice({ ...CONFIG, retention: { analysis_hours: 0, doc_hours: 0 } })).toMatch(/until you delete them/);
  });
});
