"use client";

import { useSyncExternalStore } from "react";

export type SidebarPreference = "open" | "rail" | "auto";

const KEY = "sidebar";
const listeners = new Set<() => void>();

function subscribe(onChange: () => void) {
  listeners.add(onChange);
  window.addEventListener("storage", onChange);
  return () => {
    listeners.delete(onChange);
    window.removeEventListener("storage", onChange);
  };
}

function readPreference(): SidebarPreference {
  const value = window.localStorage.getItem(KEY);
  return value === "open" || value === "rail" ? value : "auto";
}

/** useSyncExternalStore renders the server value first, so reading localStorage causes no hydration mismatch. */
export function useSidebar() {
  const preference = useSyncExternalStore(subscribe, readPreference, (): SidebarPreference => "auto");
  // To-do board: the sidebar starts collapsed; it opens only once the student opens it.
  const open = preference === "open";

  function setOpen(next: boolean) {
    window.localStorage.setItem(KEY, next ? "open" : "rail");
    listeners.forEach((notify) => notify());
  }

  return { preference, open, setOpen };
}
