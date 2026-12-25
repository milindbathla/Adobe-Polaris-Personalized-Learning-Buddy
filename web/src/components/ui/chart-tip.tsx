"use client";

import { useEffect, useState } from "react";

type Tip = { name: string; when: string; colour: string; x: number; y: number };

/** The design's hover card for chart marks: anything with data-tip (and optionally data-sub, data-colour). It repeats
 *  what the mark's own accessible name says, so screen readers skip it. */
export function ChartTip() {
  const [tip, setTip] = useState<Tip | null>(null);
  useEffect(() => {
    // As on the design: the card sits over the mark and slides along with the pointer.
    let on: HTMLElement | null = null;
    const hide = () => { on = null; setTip(null); };
    const show = (e: Event) => {
      // no card while a mark is being dragged
      if ((e as MouseEvent).buttons) return hide();
      const el = (e.target as Element).closest?.<HTMLElement>("[data-tip]") ?? null;
      if (!el) return on ? hide() : undefined;
      on = el;
      const r = el.getBoundingClientRect();
      const pointer = "clientX" in e ? (e as MouseEvent).clientX : r.left + r.width / 2;
      setTip({ name: el.dataset.tip!, when: el.dataset.sub ?? "", colour: el.dataset.colour ?? "#131313",
        x: Math.max(8, Math.min(pointer - 12, window.innerWidth - 248)), y: r.top + r.height / 2 });
    };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") hide(); };
    const events = [["mousemove", show], ["focusin", show], ["focusout", hide], ["keydown", key]] as const;
    events.forEach(([name, fn]) => document.addEventListener(name, fn as EventListener));
    document.addEventListener("scroll", hide, true);
    document.documentElement.addEventListener("mouseleave", hide);
    return () => {
      events.forEach(([name, fn]) => document.removeEventListener(name, fn as EventListener));
      document.removeEventListener("scroll", hide, true);
      document.documentElement.removeEventListener("mouseleave", hide);
    };
  }, []);
  if (!tip) return null;
  return (
    <div aria-hidden className="pointer-events-none fixed z-[100] flex min-h-11 w-max max-w-60 -translate-y-1/2 flex-col justify-center rounded-[10px] border-[1.5px] bg-surface px-2.5 py-1.5 text-ink shadow-[0_8px_22px_rgba(0,0,0,0.2)] transition-[left,top] duration-100 ease-out motion-reduce:transition-none"
      style={{ left: tip.x, top: tip.y, borderColor: tip.colour }}>
      <b className="block text-xs">{tip.name}</b>
      {tip.when && <span className="block text-[11px] font-semibold text-sub">{tip.when}</span>}
    </div>
  );
}

/** The darker shade of a row colour, for solid diamonds. */
export const deep = (hex: string) => `color-mix(in srgb, ${hex} 72%, #000)`;

/** A due date, quiz or exam: solid when done, outlined when still ahead. */
export const diamond = (hex: string, done: boolean): React.CSSProperties => done
  ? { background: deep(hex), boxShadow: "0 0 0 3px var(--color-surface)" }
  : { background: "var(--color-surface)", border: `2px solid ${deep(hex)}` };
