"use client";

import { useCallback, useSyncExternalStore } from "react";

const CHANGED = "settings:changed";
const key = (name: string) => `settings:${name}`;
/** Used when storage is blocked, so a control still responds for the rest of the visit. */
const memory = new Map<string, string>();

function subscribe(onChange: () => void) {
  window.addEventListener("storage", onChange);
  window.addEventListener(CHANGED, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(CHANGED, onChange);
  };
}

/** The same value outside React, for code that must check a setting before it acts. */
export const storedChoice = (name: string, fallback: string) => read(name) ?? fallback;

function read(name: string) {
  try {
    return window.localStorage.getItem(key(name)) ?? memory.get(name) ?? null;
  } catch {
    return memory.get(name) ?? null;
  }
}

/** A setting kept in this browser only. The server render (and the first client render) use the fallback. */
export function useStoredChoice(name: string, fallback: string) {
  const value = useSyncExternalStore(subscribe, () => read(name) ?? fallback, () => fallback);
  const set = useCallback((next: string) => {
    memory.set(name, next);
    try {
      window.localStorage.setItem(key(name), next);
    } catch {
      /* not stored; the in-memory copy covers this visit */
    }
    window.dispatchEvent(new Event(CHANGED));
  }, [name]);
  return [value, set] as const;
}
