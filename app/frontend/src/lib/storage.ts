/**
 * Web storage that never throws.  Private windows, blocked site data and
 * full quotas all make the real thing throw; the app must work without it.
 *
 * Only identifiers and credentials are ever kept here (session token, the
 * id of the analysis in progress).  Nothing derived from a log is.
 */
function wrap(storage: () => Storage) {
  return {
    get(key: string): string | null {
      try {
        return storage().getItem(key);
      } catch {
        return null;
      }
    },
    set(key: string, value: string): void {
      try {
        storage().setItem(key, value);
      } catch {
        // Storage unavailable: carry on without persistence.
      }
    },
    remove(key: string): void {
      try {
        storage().removeItem(key);
      } catch {
        // Nothing to remove from storage we cannot reach.
      }
    },
  };
}

export const local = wrap(() => window.localStorage);
export const session = wrap(() => window.sessionStorage);
