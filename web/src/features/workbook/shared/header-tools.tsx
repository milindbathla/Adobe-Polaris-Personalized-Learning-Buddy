"use client";

import { useSyncExternalStore } from "react";
import { createPortal } from "react-dom";

/** The empty slot at the right of the Workbook header. */
export const TOOLS_ID = "workbook-tools";
const never = () => () => {};

/** Draws a tab's search box or filter in the header, while its state stays in the tab. */
export function HeaderTools({ children }: { children: React.ReactNode }) {
  const slot = useSyncExternalStore(never, () => document.getElementById(TOOLS_ID), () => null);
  return slot ? createPortal(children, slot) : null;
}
