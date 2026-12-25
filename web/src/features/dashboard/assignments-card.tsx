"use client";

import { ArrowUpRight, Check, Plus } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useState } from "react";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { notify, toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { Loaded } from "./loaded";
import type { AssignmentRow } from "./types";

const WORKBOOK_ASSIGNMENTS = `${ROUTES.workbook}?tab=assignments`;

export function AssignmentsCard() {
  const state = useApi<AssignmentRow[]>("/api/dashboard/assignments");
  const [done, setDone] = useState<Record<string, boolean>>({});
  const open = state.data?.filter((a) => !done[a.id]).length;
  const doneCount = Object.values(done).filter(Boolean).length;

  /** DASH-012: done on the calendar for a deadline, in the workbook for one of the student's own. */
  async function markDone(a: AssignmentRow) {
    setDone((d) => ({ ...d, [a.id]: true }));
    try {
      const [path, body] = a.workbook
        ? [`/api/assignments/${encodeURIComponent(a.id)}`, { status: "submitted" }]
        : [`/api/timeline/events/${encodeURIComponent(a.id)}`, { action: "done" }];
      await api(path, { method: "PATCH", body: JSON.stringify(body) });
      notify(`Marked “${a.title}” as done.`);
    } catch (e) {
      setDone((d) => ({ ...d, [a.id]: false }));
      toast.error(e instanceof ApiError && e.detail ? e.detail : "Couldn't mark it done. Try again.");
    }
  }

  return (
    <Card aria-labelledby="assignments-heading" className="rise flex min-w-0 flex-1 flex-col border-hover!">
      <div className="flex items-center gap-2 pb-1">
        <h2 id="assignments-heading" className="text-xl font-extrabold">To do</h2>
        {open !== undefined && (
          <span aria-live="polite" className="rounded-full bg-fill px-2 py-px text-xs font-bold text-sub tabular-nums">
            <span key={open} className={cn("inline-block", doneCount > 0 && "bump")}>{open}</span><span className="sr-only"> open</span>
          </span>
        )}
        {/* nothing is edited on the dashboard: the Workbook opens with its Add assignment box */}
        <Link href={`${WORKBOOK_ASSIGNMENTS}&add=assignment`} className="ml-auto flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-fill px-3 text-[13px] font-bold text-ink hover:bg-hover">
          <Plus aria-hidden className="size-4" />Add to-do
        </Link>
        <Link href={WORKBOOK_ASSIGNMENTS} aria-label="Open assignments in Plan"
          className="grid size-9 place-items-center rounded-full border border-line-strong text-sub hover:bg-fill">
          <ArrowUpRight aria-hidden className="size-4" />
        </Link>
      </div>
      <Loaded state={state} label="Loading assignments">
        {(rows) =>
          rows.length ? (
            <ul>
                {rows.map((a) => (
                  <li key={a.id} className={cn("border-b border-fill last:border-0 transition-opacity duration-300 ease-(--ease)", done[a.id] && "opacity-60")}>
                    <label className="flex cursor-pointer items-center gap-3 py-[11px]">
                      <span className={cn("relative grid size-[18px] shrink-0 place-items-center rounded-[5px]", done[a.id] && "ring-pulse")}>
                        <input type="checkbox" checked={!!done[a.id]} aria-label={`Mark done: ${a.title}`}
                          onChange={(e) => e.target.checked && void markDone(a)} disabled={!!done[a.id]}
                          className="peer size-[18px] cursor-pointer appearance-none rounded-[5px] border-[1.5px] border-faint bg-surface checked:border-text checked:bg-text" />
                        {done[a.id] && <Check aria-hidden strokeWidth={3} className="tick-draw pointer-events-none absolute size-3 text-white" />}
                      </span>
                      <span className="mr-auto flex min-w-0 flex-col gap-px">
                        <b title={a.title} className={cn("truncate text-sm line-through decoration-transparent transition-[color,text-decoration-color] duration-300 ease-(--ease)", done[a.id] && "text-muted decoration-current")}>{a.title}</b>
                        <span className="text-xs text-muted">{a.meta}</span>
                      </span>
                      {a.dueToday && <Chip tone="solid" className="bg-text! text-[12px]!">Due today</Chip>}
                    </label>
                  </li>
                ))}
            </ul>
          ) : (
            <div className="flex flex-col items-center gap-1.5 pt-2 pb-1.5 text-center">
              <Image src="/images/dash/empty-todo.png" alt="" aria-hidden width={104} height={110} className="h-[110px] w-[104px] object-contain" />
              <span className="text-[13px] text-muted">Nothing due yet.</span>
            </div>
          )
        }
      </Loaded>
    </Card>
  );
}
