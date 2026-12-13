/**
 * Lightweight in-memory tab response cache (stale-while-revalidate).
 *
 * Keeps tab switching instantaneous without ever writing portfolio data to disk.
 * Automatically cleared on logout, account switch, or portfolio mutations.
 */
const store = new Map();

/** Returns a cached payload for `key`, or `undefined` when absent. */
export function getTabCache(key) {
  return store.get(key);
}

/** Stores a payload in memory under `key`. */
export function setTabCache(key, value) {
  store.set(key, value);
}

/** Deletes all cache entries whose keys start with `prefix`. */
export function clearTabCachePrefix(prefix) {
  for (const key of store.keys()) {
    if (key.startsWith(prefix)) {
      store.delete(key);
    }
  }
}

/** Clears every in-memory tab cache entry (call on logout or account switch). */
export function clearAllTabCaches() {
  store.clear();
}
