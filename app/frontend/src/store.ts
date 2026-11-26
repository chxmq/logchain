/**
 * Application state.
 *
 * Two rules keep the views honest:
 *
 * 1. Everything shown about an analysis — its result and its resolution —
 *    lives on the one `current` object, fetched whole from the server by id.
 *    Nothing is assembled from separate responses, so a resolution can never
 *    be shown beside an analysis it does not belong to.
 * 2. Every asynchronous answer is checked against the id (or selection
 *    counter) it was requested for before it is applied, so a slow response
 *    cannot overwrite a newer choice.
 *
 * The browser keeps only identifiers between visits (session token, which
 * analysis was selected or running).  History comes from the server.
 */
import { create } from "zustand";
import * as api from "./api";
import type { Analysis, AnalysisListItem, Config, DeletedData, DocList, DocUploadResult, WindowMode } from "./api";
import { formatDuration } from "./lib/format";
import { healthView, type HealthView } from "./lib/labels";
import { local } from "./lib/storage";

const ACTIVE_KEY = "logchain.active-analysis";
const SELECTED_KEY = "logchain.selected-analysis";

export type TabId = "log" | "docs" | "resolve";

interface Data {
  boot: "idle" | "loading" | "ready" | "error";
  bootError: string | null;
  config: Config | null;
  needsKey: boolean;
  keyError: string | null;
  health: HealthView;
  tab: TabId;

  history: AnalysisListItem[];
  historyError: string | null;
  /** The analysis on screen. */
  current: Analysis | null;
  currentLoading: boolean;
  currentError: string | null;
  /** The analysis being followed to completion (may differ from `current`). */
  active: Analysis | null;
  /** This clock minus the server's, estimated from the followed analysis. */
  clockSkewMs: number;
  followError: string | null;
  submitting: boolean;
  submitError: string | null;

  docs: DocList | null;
  docsError: string | null;
  docsBusy: boolean;
  docsOutcome: DocUploadResult | null;

  /** Id of the analysis a resolution is being generated for. */
  resolvingId: string | null;
  resolveError: string | null;
  resolveStopped: boolean;
}

interface Actions {
  start(): Promise<void>;
  setTab(tab: TabId): void;
  checkHealth(): Promise<void>;
  submitKey(key: string, remember: boolean): Promise<boolean>;
  forgetKey(): void;

  refreshHistory(): Promise<void>;
  submit(file: File, window: WindowMode): Promise<boolean>;
  select(id: string): Promise<void>;
  resume(): Promise<void>;
  cancel(): Promise<void>;
  remove(id: string): Promise<void>;
  eraseAll(): Promise<DeletedData>;

  refreshDocs(): Promise<void>;
  uploadDocs(files: File[]): Promise<boolean>;
  removeDoc(id: string): Promise<void>;

  resolve(): Promise<void>;
  stopResolving(): void;
}

export type AppState = Data & Actions;

const initial: Data = {
  boot: "idle",
  bootError: null,
  config: null,
  needsKey: false,
  keyError: null,
  health: { state: "unknown", detail: "" },
  tab: "log",
  history: [],
  historyError: null,
  current: null,
  currentLoading: false,
  currentError: null,
  active: null,
  clockSkewMs: 0,
  followError: null,
  submitting: false,
  submitError: null,
  docs: null,
  docsError: null,
  docsBusy: false,
  docsOutcome: null,
  resolvingId: null,
  resolveError: null,
  resolveStopped: false,
};

let pollController: AbortController | null = null;
let resolutionController: AbortController | null = null;
/** Bumped on every selection; a response for an older value is discarded. */
let selectSeq = 0;

function describe(error: unknown): string {
  if (error instanceof api.ApiError) {
    const wait = error.retryAfter;
    if (wait !== null && wait > 0 && (error.status === 429 || error.status === 503)) {
      return `${error.detail} (try again in ${formatDuration(wait * 1000)})`;
    }
    return error.detail;
  }
  return error instanceof Error ? error.message : "Something went wrong";
}

function isGone(error: unknown): boolean {
  return error instanceof api.ApiError && (error.status === 404 || error.status === 422);
}

function isUnauthorized(error: unknown): boolean {
  return error instanceof api.ApiError && error.status === 401;
}

/**
 * `updated_at` is the server's clock at its last write, so "now minus that"
 * is our clock's offset plus however stale the write is.  Staleness is never
 * negative, so the smallest value seen for a job is the best estimate.
 */
function clockSkew(analysis: Analysis, previous: number | null): number {
  const updated = analysis.updated_at ? Date.parse(analysis.updated_at) : Number.NaN;
  if (Number.isNaN(updated)) return previous ?? 0;
  const observed = Date.now() - updated;
  return previous === null ? observed : Math.min(previous, observed);
}

export const useApp = create<AppState>()((set, get) => {
  /** Apply a fresh copy of an analysis wherever that analysis is shown. */
  const apply = (analysis: Analysis): void => {
    set((state) => ({
      clockSkewMs:
        state.active?.analysis_id === analysis.analysis_id ? clockSkew(analysis, state.clockSkewMs) : state.clockSkewMs,
      active: api.isTerminal(analysis.status)
        ? state.active?.analysis_id === analysis.analysis_id
          ? null
          : state.active
        : analysis,
      current: state.current?.analysis_id === analysis.analysis_id ? analysis : state.current,
    }));
  };

  /** Poll one analysis until it finishes.  Replaces any earlier poll. */
  const follow = (id: string): void => {
    pollController?.abort();
    const controller = new AbortController();
    pollController = controller;
    api
      .pollAnalysis(id, {
        intervalMs: get().config?.poll_interval_ms ?? 1500,
        signal: controller.signal,
        onUpdate: apply,
      })
      .then(() => {
        local.remove(ACTIVE_KEY);
        void get().refreshHistory();
      })
      .catch((error: unknown) => {
        if (api.isAbort(error)) return;
        if (isGone(error)) local.remove(ACTIVE_KEY);
        set((state) => ({
          active: state.active?.analysis_id === id ? null : state.active,
          followError: isGone(error)
            ? "That analysis no longer exists on the server."
            : `Lost contact while following the analysis (${describe(error)}). It may still be running.`,
        }));
      })
      .finally(() => {
        if (pollController === controller) pollController = null;
      });
  };

  /** After a reload: pick up the running analysis and the last selection. */
  const restore = async (): Promise<void> => {
    const activeId = local.get(ACTIVE_KEY);
    const selectedId = local.get(SELECTED_KEY);
    if (activeId) {
      try {
        const analysis = await api.getAnalysis(activeId);
        if (api.isTerminal(analysis.status)) {
          local.remove(ACTIVE_KEY);
        } else {
          set({ active: analysis, followError: null, clockSkewMs: clockSkew(analysis, null) });
          follow(activeId);
        }
        if (!selectedId || selectedId === activeId) {
          set({ current: analysis });
          return;
        }
      } catch (error) {
        if (isGone(error)) local.remove(ACTIVE_KEY);
      }
    }
    if (selectedId) {
      const seq = ++selectSeq;
      try {
        const analysis = await api.getAnalysis(selectedId);
        if (seq === selectSeq) set({ current: analysis });
      } catch (error) {
        if (isGone(error)) local.remove(SELECTED_KEY);
      }
    }
  };

  const loadWorkspace = async (): Promise<void> => {
    await Promise.all([get().refreshHistory(), get().refreshDocs()]);
    await restore();
  };

  const dropWorkspace = (): void => {
    pollController?.abort();
    resolutionController?.abort();
    selectSeq += 1;
    local.remove(ACTIVE_KEY);
    local.remove(SELECTED_KEY);
    set({
      current: null,
      currentError: null,
      currentLoading: false,
      active: null,
      followError: null,
      history: [],
      docsOutcome: null,
      resolvingId: null,
      resolveError: null,
      resolveStopped: false,
    });
  };

  return {
    ...initial,

    async start() {
      if (get().boot === "loading" || get().boot === "ready") return;
      set({ boot: "loading", bootError: null });
      api.onUnauthorized((problem) =>
        set({
          needsKey: true,
          keyError: problem === "rejected" ? "The access key was not accepted. Enter it again." : null,
        }),
      );
      try {
        const config = await api.loadConfig();
        set({ config });
        if (config.auth_mode === "key" && !api.hasApiKey()) {
          set({ boot: "ready", needsKey: true });
          return;
        }
        set({ boot: "ready" });
        await loadWorkspace();
      } catch (error) {
        set({ boot: "error", bootError: describe(error) });
      }
    },

    setTab(tab) {
      set({ tab });
    },

    async checkHealth() {
      try {
        set({ health: healthView(await api.getHealth()) });
      } catch {
        set({ health: { state: "unreachable", detail: "no answer from the server" } });
      }
    },

    async submitKey(key, remember) {
      api.setApiKey(key.trim(), remember);
      set({ keyError: null });
      try {
        set({ history: await api.listAnalyses(), historyError: null });
      } catch (error) {
        set({
          needsKey: true,
          keyError: isUnauthorized(error) ? "That access key was not accepted." : describe(error),
        });
        return false;
      }
      set({ needsKey: false });
      await loadWorkspace();
      return true;
    },

    forgetKey() {
      api.clearApiKey();
      dropWorkspace();
      set({ needsKey: true, keyError: null, docs: null });
    },

    async refreshHistory() {
      try {
        set({ history: await api.listAnalyses(), historyError: null });
      } catch (error) {
        if (!isUnauthorized(error)) set({ historyError: describe(error) });
      }
    },

    async submit(file, window) {
      set({ submitting: true, submitError: null, followError: null });
      try {
        const analysis = await api.createAnalysis(file, window);
        local.set(ACTIVE_KEY, analysis.analysis_id);
        local.set(SELECTED_KEY, analysis.analysis_id);
        selectSeq += 1; // an in-flight selection must not replace the new analysis
        set({
          current: analysis,
          currentError: null,
          currentLoading: false,
          active: analysis,
          clockSkewMs: clockSkew(analysis, null),
        });
        follow(analysis.analysis_id);
        void get().refreshHistory();
        return true;
      } catch (error) {
        set({ submitError: describe(error) });
        return false;
      } finally {
        set({ submitting: false });
      }
    },

    async select(id) {
      const seq = ++selectSeq;
      set({ currentLoading: true, currentError: null });
      try {
        const analysis = await api.getAnalysis(id);
        if (seq !== selectSeq) return; // superseded by a newer selection
        local.set(SELECTED_KEY, id);
        set({ current: analysis, currentLoading: false });
        if (!api.isTerminal(analysis.status) && get().active?.analysis_id !== id) {
          // Running, but not the one we are following (started elsewhere).
          local.set(ACTIVE_KEY, id);
          set({ active: analysis, followError: null, clockSkewMs: clockSkew(analysis, null) });
          follow(id);
        }
      } catch (error) {
        if (seq !== selectSeq) return;
        set({ currentLoading: false, currentError: `Could not open that analysis: ${describe(error)}` });
        if (isGone(error)) void get().refreshHistory();
      }
    },

    async resume() {
      set({ followError: null });
      await restore();
    },

    async cancel() {
      const id = get().active?.analysis_id;
      if (!id) return;
      try {
        apply(await api.cancelAnalysis(id));
      } catch (error) {
        set({ followError: `Could not cancel: ${describe(error)}` });
      }
    },

    async remove(id) {
      try {
        await api.deleteAnalysis(id);
      } catch (error) {
        if (!isGone(error)) {
          set({ historyError: `Could not delete: ${describe(error)}` });
          return;
        }
      }
      if (get().active?.analysis_id === id) {
        pollController?.abort();
        local.remove(ACTIVE_KEY);
        set({ active: null });
      }
      if (get().current?.analysis_id === id) {
        selectSeq += 1;
        local.remove(SELECTED_KEY);
        set({ current: null, currentError: null });
      }
      set((state) => ({ history: state.history.filter((item) => item.analysis_id !== id), historyError: null }));
    },

    async eraseAll() {
      const deleted = await api.deleteAllData();
      dropWorkspace();
      await get().refreshDocs();
      return deleted;
    },

    async refreshDocs() {
      try {
        set({ docs: await api.listDocs(), docsError: null });
      } catch (error) {
        if (!isUnauthorized(error)) set({ docsError: describe(error) });
      }
    },

    async uploadDocs(files) {
      set({ docsBusy: true, docsError: null, docsOutcome: null });
      try {
        set({ docsOutcome: await api.uploadDocs(files) });
        await get().refreshDocs();
        return true;
      } catch (error) {
        set({ docsError: describe(error) });
        return false;
      } finally {
        set({ docsBusy: false });
      }
    },

    async removeDoc(id) {
      try {
        await api.deleteDoc(id);
      } catch (error) {
        if (!isGone(error)) {
          set({ docsError: `Could not delete: ${describe(error)}` });
          return;
        }
      }
      await get().refreshDocs();
    },

    async resolve() {
      const target = get().current;
      if (!target || target.status !== "completed" || get().resolvingId) return;
      const id = target.analysis_id;
      const controller = new AbortController();
      resolutionController = controller;
      set({ resolvingId: id, resolveError: null, resolveStopped: false });
      try {
        const resolution = await api.createResolution(id, controller.signal);
        // Attach it only to the analysis it was generated for.
        set((state) => ({
          current: state.current?.analysis_id === id ? { ...state.current, resolution } : state.current,
        }));
        void get().refreshHistory();
      } catch (error) {
        if (api.isAbort(error)) set({ resolveStopped: true });
        else set({ resolveError: describe(error) });
      } finally {
        if (resolutionController === controller) resolutionController = null;
        set((state) => (state.resolvingId === id ? { resolvingId: null } : {}));
      }
    },

    stopResolving() {
      resolutionController?.abort();
    },
  };
});

/** Return the store to its initial state (tests). */
export function resetStore(): void {
  pollController?.abort();
  resolutionController?.abort();
  pollController = null;
  resolutionController = null;
  selectSeq = 0;
  useApp.setState(initial);
}
