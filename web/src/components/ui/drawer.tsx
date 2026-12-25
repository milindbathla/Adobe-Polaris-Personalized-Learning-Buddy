"use client";

import { X } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/cn";
import { notify } from "./toast";

const noSubscribe = () => () => {};

const FOCUSABLE = 'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])';

const focusable = (el: HTMLElement) => [...el.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((x) => x.getClientRects().length);
const toastButtons = () => [...document.querySelectorAll<HTMLElement>("[data-toast] button")];

/** Whether closing would lose input. A sent form that has since emptied its text boxes (at once, or after saving) has
 *  nothing left to lose. */
function unsaved(panel: HTMLElement | null, input: { typed: boolean; sent: boolean }) {
  if (input.typed && input.sent) {
    const boxes = panel?.querySelectorAll<HTMLInputElement>('textarea, input:not([type]), input[type="text"]');
    if (boxes && ![...boxes].some((x) => x.value.trim())) input.typed = false;
  }
  return input.typed || !!panel?.querySelector("[data-dirty]");
}

/** Tab stays inside the panel (and any `extra` controls outside it, which come after its last one). */
export function trap(e: React.KeyboardEvent<HTMLElement>, extra: HTMLElement[] = []) {
  if (e.key !== "Tab") return;
  const inside = focusable(e.currentTarget), all = [...inside, ...extra];
  const first = all[0], last = all[all.length - 1], at = document.activeElement;
  // the extras are elsewhere in the page, so the step onto the first one is made by hand
  if (extra.length && !e.shiftKey && at === inside[inside.length - 1]) { e.preventDefault(); extra[0].focus(); return; }
  if (e.shiftKey && (at === first || at === e.currentTarget)) { e.preventDefault(); last?.focus(); }
  else if (!e.shiftKey && at === last) { e.preventDefault(); first?.focus(); }
}

/** `box` is the centred box of the dashboard's View all, for forms and anything read at length. `panel` sits under the
 *  top bar like notifications, for short lists you glance at. */
const LOOK = {
  box: ["bg-ink/35", "inset-0 m-auto h-fit max-h-[calc(100dvh-64px)] w-[min(674px,calc(100vw-32px))] shadow-[0_24px_64px_rgba(0,0,0,0.28)]"],
  panel: ["", "top-[60px] right-3 max-h-[calc(100dvh-76px)] w-[min(400px,calc(100vw-24px))] border border-line shadow-[0_18px_48px_rgb(0_0_0/0.16)] sm:right-5"],
} as const;

/** A details modal. Closes on Escape, browser Back or a click on the scrim; once something
 *  has been typed (or a child sets data-dirty) the scrim does nothing and Escape asks for a second press. Holds the
 *  keyboard focus and returns it to the opener. Rendered into <body> so it
 *  sits above the top bar and any tabs, whatever stacking layer the component that opens it is in (e.g. Settings tabs).
 *  The server render and hydration keep it in place, so a drawer opened from the URL hydrates without a mismatch. */
export function Drawer({ title, subtitle, eyebrow, onClose, footer, children, variant = "box" }: {
  variant?: keyof typeof LOOK;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  eyebrow?: React.ReactNode;
  onClose: () => void;
  footer?: React.ReactNode;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLElement>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });
  const input = useRef({ typed: false, sent: false });
  const warned = useRef(false);

  // Read during the first render: an autoFocus field inside the panel takes the focus before effects run.
  const [opener] = useState(() => (typeof document === "undefined" ? null : (document.activeElement as HTMLElement | null)));

  useEffect(() => {
    if (!ref.current?.contains(document.activeElement)) ref.current?.focus();
    const onBack = () => close.current();
    const onKey = (e: KeyboardEvent) => {
      // Tab from a toast button (Undo, Dismiss): the next toast button, or back into the panel
      const toasts = e.key === "Tab" ? toastButtons() : [];
      const i = toasts.indexOf(e.target as HTMLElement);
      if (i >= 0 && ref.current) {
        const inside = focusable(ref.current);
        e.preventDefault();
        (toasts[i + (e.shiftKey ? -1 : 1)] ?? inside[e.shiftKey ? inside.length - 1 : 0])?.focus();
        return;
      }
      if (e.key !== "Escape") return;
      if (!warned.current && unsaved(ref.current, input.current)) {
        warned.current = true;
        return notify("Press Esc again to close and discard what you typed.");
      }
      close.current();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("popstate", onBack);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("popstate", onBack);
      opener?.focus();
    };
  }, [opener]);

  const live = useSyncExternalStore(noSubscribe, () => true, () => false);
  const panel = (
    <>
    <div aria-hidden onClick={() => { if (!unsaved(ref.current, input.current)) onClose(); }} className={cn("fixed inset-0 z-40", LOOK[variant][0])} />
    <aside
      ref={ref}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      onKeyDown={(e) => trap(e, toastButtons())}
      onInput={() => { input.current = { typed: true, sent: false }; warned.current = false; }}
      onSubmit={() => { input.current.sent = true; }}
      aria-label={typeof title === "string" ? title : "Details"}
      className={cn("fixed z-40 flex flex-col overflow-hidden rounded-[20px] bg-surface outline-none", LOOK[variant][1])}
      style={{ outline: "none" }}
    >
      <header className="flex items-start gap-3 border-b border-line px-6 py-4">
        <div className="min-w-0 flex-1">
          {eyebrow && <div className="mb-1 text-xs font-semibold text-muted">{eyebrow}</div>}
          <h2 className="text-xl font-extrabold wrap-anywhere text-ink">{title}</h2>
          {subtitle && <p className="text-[13px] text-muted">{subtitle}</p>}
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="grid size-8 place-items-center rounded-full hover:bg-hover">
          <X className="size-4" />
        </button>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-6 py-5">
        {children}
      </div>
      {footer && <footer className="flex flex-wrap items-center gap-2 border-t border-line px-6 py-4">{footer}</footer>}
    </aside>
    </>
  );
  return live ? createPortal(panel, document.body) : panel;
}
