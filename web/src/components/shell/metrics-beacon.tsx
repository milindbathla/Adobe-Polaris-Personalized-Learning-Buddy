"use client";

import { useEffect } from "react";
import { BUDDY_EVENT } from "@/lib/buddy";
import { sessionRef, track } from "@/lib/track";

/** Records that the Ask Buddy entry point was shown, and that it was opened, once per browser session each. No UI. */
export function MetricsBeacon() {
  useEffect(() => {
    const ref = sessionRef();
    if (!ref) return;
    const once = (kind: "exposure" | "app_open") => {
      try {
        if (sessionStorage.getItem(`metrics:${kind}`)) return;
        sessionStorage.setItem(`metrics:${kind}`, "1");
      } catch { return; }
      track({ kind, ref });
    };
    once("exposure");
    const open = () => once("app_open");
    window.addEventListener(BUDDY_EVENT, open);
    return () => window.removeEventListener(BUDDY_EVENT, open);
  }, []);
  return null;
}
