import { ArrowLeft } from "lucide-react";
import { cn } from "@/lib/cn";

const FACE = "col-start-1 row-start-1 flex items-center justify-center gap-1.5 whitespace-nowrap transition-all duration-200 motion-reduce:transition-none";

/** The face of a button that opens and closes something: while open it slides over to a "go back" face.
 *  Both faces share one cell, so the button keeps its width. */
export function ToggleLabel({ open, close = "Back", children }: { open: boolean; close?: string; children: React.ReactNode }) {
  return (
    <span className="grid">
      <span className={cn(FACE, open && "invisible -translate-y-2 opacity-0")}>{children}</span>
      <span className={cn(FACE, !open && "invisible translate-y-2 opacity-0")}><ArrowLeft aria-hidden className="size-4" />{close}</span>
    </span>
  );
}
