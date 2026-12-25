"use client";

import { useMemo, useSyncExternalStore } from "react";

/** Onboarding answers, kept in sessionStorage under "lc:<key>" (memory only if storage is blocked). */
const listeners = new Set<() => void>();
const memory = new Map<string, string>();

function raw(key: string): string | null {
  try {
    return window.sessionStorage.getItem(`lc:${key}`);
  } catch {
    return memory.get(key) ?? null;
  }
}

function parse<T>(value: string | null): T | null {
  if (value == null) return null;
  try {
    return JSON.parse(value) as T;
  } catch {
    return null;
  }
}

export function lcGet<T>(key: string): T | null {
  return parse<T>(raw(key));
}

export function lcSet(key: string, value: unknown) {
  const json = JSON.stringify(value);
  memory.set(key, json);
  try {
    window.sessionStorage.setItem(`lc:${key}`, json);
  } catch {
    // storage blocked: the in-memory copy is used
  }
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

/** Renders null on the server and during hydration, then the stored value. */
export function useStored<T>(key: string): T | null {
  const value = useSyncExternalStore(subscribe, () => raw(key), () => null);
  return useMemo(() => parse<T>(value), [value]);
}
