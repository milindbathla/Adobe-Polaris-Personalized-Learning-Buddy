"use client";

import { useState, useSyncExternalStore } from "react";

const KEY = "compass:goals-hide-past";
const none = () => () => {};
const stored = () => { try { return localStorage.getItem(KEY) === "1"; } catch { return false; } };

/** Whether past semesters show on Goals. "Hide past" is remembered in this browser. */
export function useShowPast() {
  const saved = useSyncExternalStore(none, stored, () => false);
  const [picked, setPicked] = useState<boolean | null>(null);
  const hidden = picked ?? saved;
  const toggle = () => {
    try { localStorage.setItem(KEY, hidden ? "0" : "1"); } catch { /* blocked: the choice lasts until the page is left */ }
    setPicked(!hidden);
  };
  return [!hidden, toggle] as const;
}
