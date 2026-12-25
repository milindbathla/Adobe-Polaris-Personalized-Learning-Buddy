import { useSyncExternalStore } from "react";

export function readStore<T>(key: string, fallback: T): T {
  try {
    const raw = sessionStorage.getItem(`lc:${key}`);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

export function writeStore(key: string, value: unknown) {
  try {
    sessionStorage.setItem(`lc:${key}`, JSON.stringify(value));
  } catch {}
}

const subscribe = () => () => {};

/** False on the server and during hydration, true afterwards: only then is sessionStorage safe to read. */
export function useHydrated() {
  return useSyncExternalStore(subscribe, () => true, () => false);
}
