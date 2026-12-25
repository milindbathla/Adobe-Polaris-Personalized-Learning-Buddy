"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { cn } from "@/lib/cn";

/** Tabs with a highlight that glides to the chosen option (0.3 s). The first paint has no glide. */
export function Segmented<T extends string>({ label, options, value, onChange, className }: {
  label: string;
  options: ReadonlyArray<{ value: T; label: React.ReactNode }>;
  value: T;
  onChange: (value: T) => void;
  className?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [pill, setPill] = useState<{ left: number; width: number } | null>(null);
  const [ready, setReady] = useState(false);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      const on = el.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
      if (on) setPill({ left: on.offsetLeft, width: on.offsetWidth });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    const t = requestAnimationFrame(() => setReady(true));
    return () => { ro.disconnect(); cancelAnimationFrame(t); };
  }, [value, options]);

  function onKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    // Step from the focused tab: a view that is not available yet leaves the selection where it was.
    const tabs = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
    const next = (tabs.indexOf(e.target as HTMLButtonElement) + step + options.length) % options.length;
    onChange(options[next].value);
    tabs[next]?.focus();
  }

  return (
    <div ref={box} role="tablist" aria-label={label} onKeyDown={onKeyDown} className={cn("relative inline-flex gap-0.5 rounded-full bg-hover/70 p-1", className)}>
      {pill && (
        <span aria-hidden data-no-motion className={cn("absolute top-1 bottom-1 left-0 rounded-full bg-surface shadow-sm", ready && "transition-[transform,width] duration-300 ease-[cubic-bezier(0.2,0.7,0.3,1)]")}
          style={{ width: pill.width, transform: `translateX(${pill.left}px)` }} />
      )}
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="tab"
          aria-selected={o.value === value}
          tabIndex={o.value === value ? 0 : -1}
          onClick={() => onChange(o.value)}
          className={cn(
            "relative inline-flex h-7 items-center gap-1.5 rounded-full px-3 text-[13px] font-semibold whitespace-nowrap",
            o.value === value ? "font-bold text-ink" : "text-sub hover:bg-hover",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
