"use client";

import { useEffect, useRef, useState } from "react";

/** A row whose details open over the page: on hover or keyboard focus, and held open once clicked (`pinned`). */
export function RowOverlay({ pinned, onUnpin, details, label, children }: {
  pinned: boolean;
  onUnpin: () => void;
  /** Built only while open. */
  details: () => React.ReactNode;
  label: string;
  children: React.ReactNode;
}) {
  const [hover, setHover] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const open = pinned || hover;
  const wait = (value: boolean, ms: number) => { clearTimeout(timer.current); timer.current = setTimeout(() => setHover(value), ms); };
  const close = () => { clearTimeout(timer.current); setHover(false); if (pinned) onUnpin(); };

  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => {
    if (!pinned) return;
    // a press on something the click removed (an "Add" button) is not outside the card
    const outside = (e: PointerEvent) => { if (e.target instanceof Node && e.target.isConnected && !root.current?.contains(e.target)) onUnpin(); };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [pinned, onUnpin]);

  return (
    <div ref={root} className="relative min-w-0 flex-1" onPointerEnter={(e) => e.pointerType === "mouse" && wait(true, 80)} onPointerLeave={() => wait(false, 50)}
      onKeyDown={(e) => { if (open && e.key === "Escape") { e.stopPropagation(); close(); } }}
      onBlur={(e) => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) close(); }}>
      {children}
      {open && (
        // padding, not margin: the pointer can cross to the card without leaving the row
        <div data-pop className="absolute top-full right-0 left-0 z-30 pt-1.5">
          <div role="group" aria-label={label} style={{ animationDuration: "100ms" }} className="fade-in max-h-[min(520px,60vh)] overflow-y-auto rounded-2xl border border-ink bg-surface p-4 text-left shadow-[0_16px_40px_rgba(0,0,0,0.18)]">
            {details()}
          </div>
        </div>
      )}
    </div>
  );
}
