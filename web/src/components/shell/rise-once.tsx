"use client";

import { usePathname } from "next/navigation";
import { useLayoutEffect } from "react";

const seen = new Set<string>();

/** A page's blocks rise in on its first visit only (globals.css reads data-seen). A full reload starts over. */
export function RiseOnce() {
  const path = usePathname();
  useLayoutEffect(() => {
    document.documentElement.toggleAttribute("data-seen", seen.has(path));
    seen.add(path);
  }, [path]);
  return null;
}
