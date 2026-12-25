"use client";

import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";
import { useEffect, useState } from "react";
import { cn } from "@/lib/cn";

const EVENT = "app:toast";

export type ToastTone = "info" | "success" | "error";
interface ToastItem { id: number; message: string; tone: ToastTone; undo?: () => void; life?: number }

/** Show a short message at the bottom of the screen. The tone defaults to info; errors stay longer. */
export function notify(message: string, tone: ToastTone = "info") {
  window.dispatchEvent(new CustomEvent(EVENT, { detail: { message, tone } }));
}

/** A message with an Undo button and a thin bar that drains while Undo is still available (default 5 s). */
export function notifyUndo(message: string, undo: () => void, ms = 5000) {
  window.dispatchEvent(new CustomEvent(EVENT, { detail: { message, tone: "info", undo, life: ms } }));
}

export const toast = {
  info: (m: string) => notify(m, "info"),
  success: (m: string) => notify(m, "success"),
  error: (m: string) => notify(m, "error"),
};

/** For controls whose next screen or feature does not exist yet. */
export function notReady(feature: string) {
  notify(`${feature} is not ready yet.`);
}

const ICON = { info: Info, success: CheckCircle2, error: AlertCircle };
const LIFE = { info: 3500, success: 3500, error: 7000 };

/** Up to three stacked toasts, newest at the bottom; each can be dismissed. Errors are announced assertively. */
export function Toaster() {
  const [items, setItems] = useState<ToastItem[]>([]);
  // While a side drawer is open, toasts show at the top so they do not cover its buttons.
  const [atTop, setAtTop] = useState(false);

  useEffect(() => {
    let id = 0;
    const show = (e: Event) => {
      const d = (e as CustomEvent<{ message: string; tone?: ToastTone; undo?: () => void; life?: number } | string>).detail;
      const item = typeof d === "string" ? { message: d, tone: "info" as const } : { message: d.message, tone: d.tone ?? "info", undo: d.undo, life: d.life };
      const next = { ...item, id: ++id };
      setAtTop(!!document.querySelector('aside[role="dialog"][aria-modal="true"]'));
      setItems((xs) => [...xs.filter((x) => x.message !== next.message), next].slice(-3));
      setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== next.id)), next.life ?? LIFE[next.tone]);
    };
    window.addEventListener(EVENT, show);
    return () => window.removeEventListener(EVENT, show);
  }, []);

  const dismiss = (id: number) => setItems((xs) => xs.filter((x) => x.id !== id));
  return (
    <div className={cn("pointer-events-none fixed inset-x-0 z-[60] flex flex-col items-center gap-2 px-4", atTop ? "bottom-24 md:top-4 md:bottom-auto" : "bottom-24 md:bottom-6")}>
      {items.map((t) => {
        const Icon = ICON[t.tone];
        return (
          <div key={t.id} data-toast role={t.tone === "error" ? "alert" : "status"} aria-live={t.tone === "error" ? "assertive" : "polite"}
            className={cn("pointer-events-auto relative flex max-w-[min(560px,calc(100vw-32px))] items-center gap-2.5 rounded-full py-2.5 pr-2 pl-4 text-sm font-semibold text-white shadow-lg",
              t.tone === "error" ? "bg-[#b42318]" : t.tone === "success" ? "bg-[#166534]" : "bg-ink")}>
            <Icon aria-hidden className="size-4 shrink-0" />
            <span className="min-w-0">{t.message}</span>
            {t.undo && (
              <button type="button" onClick={() => { t.undo?.(); dismiss(t.id); }} className="shrink-0 rounded-full bg-white/15 px-3 py-1 text-[13px] font-bold hover:bg-white/25">Undo</button>
            )}
            <button type="button" aria-label="Dismiss" onClick={() => dismiss(t.id)} className="grid size-6 shrink-0 place-items-center rounded-full hover:bg-white/15">
              <X className="size-3.5" />
            </button>
            {t.undo && <span aria-hidden className="drain absolute inset-x-4 bottom-0 h-0.5 rounded-full bg-white/60" style={{ "--life": `${t.life ?? 5000}ms` } as React.CSSProperties} />}
          </div>
        );
      })}
    </div>
  );
}
