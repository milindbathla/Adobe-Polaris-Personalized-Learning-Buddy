"use client";

import { useEffect, useRef } from "react";
import { cn } from "@/lib/cn";

export type LiveOrbState = "idle" | "listening" | "thinking";

/** Idea 15: a big Buddy orb that breathes and blinks, glances toward the pointer, ripples while listening and spins
 *  its ring faster while thinking. Decoration only; the words beside it say what is happening. */
export function LivingOrb({ state, className }: { state: LiveOrbState; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const move = (e: PointerEvent) => {
      const el = ref.current;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const dx = e.clientX - (r.left + r.width / 2);
      const dy = e.clientY - (r.top + r.height / 2);
      const d = Math.hypot(dx, dy) || 1;
      const k = Math.min(1, d / 220) * 5;
      el.style.setProperty("--ex", `${(dx / d) * k}px`);
      el.style.setProperty("--ey", `${(dy / d) * k}px`);
    };
    window.addEventListener("pointermove", move, { passive: true });
    return () => window.removeEventListener("pointermove", move);
  }, []);

  return (
    <span ref={ref} aria-hidden data-s={state} className={cn("live-orb relative inline-block size-[120px] shrink-0", className)}>
      <span className="live-glow" />
      <span className="live-ring" />
      <span className="live-core" />
      <span className="live-wave" />
      <span className="live-wave" style={{ animationDelay: "1s" }} />
      <span className="live-eyes"><i /><i /></span>
    </span>
  );
}
