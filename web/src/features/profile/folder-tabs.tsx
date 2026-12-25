"use client";

import { useRef } from "react";
import { cn } from "@/lib/cn";

/** The folder-tab outline from the boards (46 x 36 at rest, 46 x 44 when selected). */
const CURVE = "M0 0H6C17 0 23 3 31 11L56 46C62 55 67 60 76 60H0Z";

export interface FolderTab<T extends string> { id: T; label: string }

/** Folder tabs with the panel they control. Arrow keys, Home and End move between tabs (only the selected tab is in the Tab order). */
export function FolderTabs<T extends string>({ label, idBase, tabs, value, onChange, children }: {
  label: string;
  /** Prefix for the tab and panel ids. */
  idBase: string;
  tabs: ReadonlyArray<FolderTab<T>>;
  value: T;
  onChange: (id: T) => void;
  children: React.ReactNode;
}) {
  const list = useRef<HTMLDivElement>(null);

  function onKeyDown(e: React.KeyboardEvent) {
    const at = tabs.findIndex((t) => t.id === value);
    const next = e.key === "ArrowRight" ? (at + 1) % tabs.length : e.key === "ArrowLeft" ? (at - 1 + tabs.length) % tabs.length
      : e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : -1;
    if (next < 0) return;
    e.preventDefault();
    onChange(tabs[next].id);
    list.current?.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus();
  }

  return (
    <>
      <div ref={list} role="tablist" aria-label={label} onKeyDown={onKeyDown} className="relative z-30 -mb-[18px] flex items-end pt-1 max-lg:overflow-x-auto max-lg:pt-3 max-lg:pr-7">
        {tabs.map((t, i) => {
          const on = t.id === value;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              id={`${idBase}-tab-${t.id}`}
              aria-selected={on}
              aria-controls={`${idBase}-panel`}
              tabIndex={on ? 0 : -1}
              onClick={() => onChange(t.id)}
              style={{ zIndex: on ? 10 : 5 - i }}
              className={cn(
                "group relative -mr-7 flex h-11 shrink-0 items-end bg-transparent p-0 outline-none [clip-path:inset(-24px_-24px_0_-24px)]",
                on ? "[filter:drop-shadow(0_-3px_7px_rgba(19,19,19,0.18))]" : "[filter:drop-shadow(0_-2px_5px_rgba(19,19,19,0.14))]",
              )}
            >
              <span className="inline-flex h-9 items-center rounded-tl-[14px] bg-hover pr-1 pl-5 text-[14.5px] leading-none font-bold whitespace-nowrap text-sub transition-[height,background-color,color] group-hover:bg-fill group-hover:text-ink group-focus-visible:outline-2 group-focus-visible:outline-offset-2 group-focus-visible:outline-accent group-aria-selected:h-11 group-aria-selected:bg-surface group-aria-selected:text-[15px] group-aria-selected:text-ink">
                {t.label}
              </span>
              <svg aria-hidden width="46" height={on ? 44 : 36} viewBox="0 0 76 60" preserveAspectRatio="none" className="-ml-px block flex-none">
                <path d={CURVE} className={cn("transition-colors", on ? "fill-surface" : "fill-hover group-hover:fill-fill")} />
              </svg>
            </button>
          );
        })}
      </div>
      <div
        role="tabpanel"
        id={`${idBase}-panel`}
        aria-labelledby={`${idBase}-tab-${value}`}
        tabIndex={0}
        className="relative z-20 rounded-[0_22px_22px_22px] bg-surface px-7 max-sm:px-4 pt-[26px] pb-[30px] shadow-[0_10px_34px_-16px_rgba(19,19,19,0.14),0_1px_3px_rgba(19,19,19,0.04)] outline-none focus-visible:outline-2 focus-visible:outline-accent"
      >
        {children}
      </div>
    </>
  );
}
