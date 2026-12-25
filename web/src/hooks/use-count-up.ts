"use client";

import { useEffect, useRef, useState } from "react";

/** True when the user asked for less motion; the numbers then show their final value at once. */
function reduced() {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Counts from 0 up to `target` over `ms`, starting when the element is on screen (or at once without a ref).
 * Returns the number to show and a ref to put on the element that triggers it.
 */
export function useCountUp<T extends Element = HTMLElement>(target: number, ms = 900) {
  const ref = useRef<T>(null);
  const [value, setValue] = useState(0);

  useEffect(() => {
    if (reduced()) { const id = requestAnimationFrame(() => setValue(target)); return () => cancelAnimationFrame(id); }
    let raf = 0;
    const run = () => {
      const t0 = performance.now();
      const step = (now: number) => {
        const p = Math.min(1, (now - t0) / ms);
        setValue(target * (1 - Math.pow(1 - p, 3)));
        if (p < 1) raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    };
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") { run(); return () => cancelAnimationFrame(raf); }
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { io.disconnect(); run(); } }, { threshold: 0.3 });
    io.observe(el);
    return () => { io.disconnect(); cancelAnimationFrame(raf); };
  }, [target, ms]);

  return { value, ref };
}
