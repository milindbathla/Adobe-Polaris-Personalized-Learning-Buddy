"use client";

import { useCallback, useMemo, useSyncExternalStore } from "react";
import type { User } from "@/types/core";
import { useApi } from "@/hooks/use-api";
import { notify } from "@/components/ui/toast";
import { saveSection, type ProfileData } from "@/features/profile/saved";

/**
 * The student's own checklist of topics they have finished (saved with their account), and the SPI they enter at the end
 * of a semester (kept in this browser, per student). Both only colour the plan screens and change nothing in the plan.
 */
const CHANGED = "compass:topic-checks-changed";
const checksKey = (sid: string) => `compass:topic-checks:${sid}`;
const spiKey = (sid: string) => `compass:spi:${sid}`;

function read(key: string): string {
  try { return localStorage.getItem(key) ?? ""; } catch { return ""; }
}
function parse<T>(raw: string): Record<string, T> {
  try { return raw ? (JSON.parse(raw) as Record<string, T>) : {}; } catch { return {}; }
}
function write(key: string, value: unknown) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage full or blocked: the change lasts until the page is left */ }
  window.dispatchEvent(new Event(CHANGED));
}
function subscribe(notify: () => void) {
  window.addEventListener(CHANGED, notify);
  window.addEventListener("storage", notify);
  return () => { window.removeEventListener(CHANGED, notify); window.removeEventListener("storage", notify); };
}

export function useTopicChecks() {
  const sid = useApi<User>("/api/me").data?.studentId;
  const stored = useApi<ProfileData>("/api/me/profile");
  const rawChecks = useSyncExternalStore(subscribe, () => (sid ? read(checksKey(sid)) : ""), () => "");
  const rawSpi = useSyncExternalStore(subscribe, () => (sid ? read(spiKey(sid)) : ""), () => "");
  // ticks made before they were saved on the server stay in this browser until the next tick saves them all
  const local = useMemo(() => parse<string[]>(rawChecks), [rawChecks]);
  const checks = (stored.data?.topics as Record<string, string[]> | undefined) ?? local;
  const spis = useMemo(() => parse<string>(rawSpi), [rawSpi]);

  const toggle = (code: string, topic: string) => {
    if (!sid || !stored.data) return;
    const list = new Set(checks[code] ?? []);
    if (list.has(topic)) list.delete(topic); else list.add(topic);
    const next = { ...checks, [code]: [...list] };
    stored.setData({ ...stored.data, topics: next });
    void saveSection("topics", next).then((ok) => { if (!ok) notify("That tick couldn’t be saved. Try again."); });
  };
  const setSpi = useCallback((semester: number, value: string) => {
    if (!sid) return;
    write(spiKey(sid), { ...parse<string>(read(spiKey(sid))), [semester]: value });
  }, [sid]);

  return {
    ready: !!sid && !!stored.data,
    /** Topic names the student ticked for the course. */
    done: (code: string) => checks[code] ?? [],
    /** Whether the student has ticked anything for the course at all. */
    started: (code: string) => (checks[code]?.length ?? 0) > 0,
    toggle,
    spi: (semester: number) => spis[semester] ?? "",
    setSpi,
  };
}
