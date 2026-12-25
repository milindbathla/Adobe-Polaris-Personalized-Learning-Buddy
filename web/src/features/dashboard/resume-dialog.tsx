"use client";

import { X } from "lucide-react";
import Link from "next/link";
import { trap } from "@/components/ui/drawer";
import { cn } from "@/lib/cn";
import { ICONS, TONE } from "./resume-looks";
import type { ResumeItem } from "./types";

/** "View all": every piece of unfinished work, in the design's box. */
export function ResumeDialog({ items, onClose }: { items: ResumeItem[]; onClose: () => void }) {
  return (
    <dialog ref={(el) => { if (el && !el.open) el.showModal(); }} aria-labelledby="resume-all" onKeyDown={trap}
      onCancel={(e) => { e.preventDefault(); onClose(); }} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      className="m-auto max-h-[calc(100dvh-64px)] w-[min(674px,calc(100vw-32px))] rounded-[20px] bg-surface p-0 text-text shadow-[0_24px_64px_rgba(0,0,0,0.28)] backdrop:bg-ink/35">
      {/* the padding is on this inner box, so a click on it is not a click on the backdrop */}
      <div className="px-4 pt-5 pb-3">
        <div className="flex items-center gap-2 px-3.5 pb-3">
          <h2 id="resume-all" className="text-xl font-extrabold text-ink">Pick up where you left off</h2>
          <span className="rounded-full bg-hover px-2 py-px text-xs font-bold text-sub tabular-nums">{items.length}</span>
          <button type="button" aria-label="Close" onClick={onClose} className="ml-auto grid size-[34px] shrink-0 place-items-center rounded-full bg-fill text-ink hover:bg-hover">
            <X aria-hidden className="size-4" />
          </button>
        </div>
        <ul>
          {items.map((item) => {
            const Icon = ICONS[item.kind];
            const tone = TONE[item.kind];
            const body = (
              <>
                <span className={cn("grid size-[38px] shrink-0 place-items-center rounded-xl", tone.soft, tone.ink)}><Icon aria-hidden className="size-[18px]" /></span>
                <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="truncate text-xs text-muted">{item.context}</span>
                  <b className="truncate text-sm leading-tight text-ink" title={item.title}>{item.title}</b>
                </span>
                {item.progress === undefined ? (
                  <span className="w-[148px] shrink-0 truncate text-right text-xs text-muted max-sm:hidden">{item.meta}</span>
                ) : (
                  <span className="flex w-[148px] shrink-0 items-center justify-end gap-2 max-sm:hidden">
                    <span aria-hidden className="flex h-[7px] w-[104px] overflow-hidden rounded-full"
                      style={{ backgroundImage: `repeating-linear-gradient(90deg, ${tone.hex}40 0 2px, transparent 2px 5px)` }}>
                      <span className={cn("h-full rounded-full", tone.bg)} style={{ width: `${item.progress}%` }} />
                    </span>
                    <span className="w-9 text-right text-xs text-sub tabular-nums">{item.progress}%</span>
                  </span>
                )}
                <span className="flex w-[112px] shrink-0 justify-end">
                  <span className="rounded-full bg-hover px-3.5 py-2 text-[13px] font-bold whitespace-nowrap text-ink">{item.action}</span>
                </span>
              </>
            );
            const row = "flex items-center gap-3 border-b border-fill px-3.5 py-3.5";
            return (
              <li key={item.id}>
                {item.href
                  ? <Link href={item.href} onClick={onClose} className={cn(row, "rounded-xl hover:bg-page")}>{body}</Link>
                  : <div className={cn(row, "opacity-60")}>{body}</div>}
              </li>
            );
          })}
        </ul>
        {!items.length && <p className="px-3.5 py-6 text-center text-sm text-muted">You are all caught up.</p>}
      </div>
    </dialog>
  );
}
