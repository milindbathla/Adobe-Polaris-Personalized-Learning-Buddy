"use client";

import { CirclePlay, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Button, buttonClass } from "@/components/ui/button";
import { trap } from "@/components/ui/drawer";
import { api, ApiError } from "@/lib/api";
import { ProgressBar } from "@/components/ui/progress";
import { notify } from "@/components/ui/toast";
import { cn } from "@/lib/cn";
import { APP_NAME, ASSISTANT_NAME, ROUTES } from "@/lib/constants";
import { dayIndex, formatDay } from "./timeline-math";
import { MaterialPicker } from "./material-picker";
import { afterWrite, MoveEventForm, type Written } from "./event-form";
import type { TimelineItem, TimelineRow } from "./types";

/** The pill over the title, and the button that takes the student to the work. */
function kindOf(item: TimelineItem, tab: string) {
  const quiz = item.rowId === "due:quiz" || tab === "quizzes";
  if (item.rowId === "due:assignment" || tab === "assignments") return { kind: "Assignment", cta: "Open assignment" };
  if (quiz) return { kind: "Scheduled quiz", cta: "Open quiz" };
  if (item.test || tab === "exams") return { kind: "Exam", cta: "Open exam prep" };
  const kind = item.provisional ? "Planned ahead · goes on your calendar nearer the time" : item.type === "topic" ? (item.rowId.startsWith("course:") ? "Course topic" : "Skill block")
    : item.type === "session" ? "Session" : "Goal-based event";
  return { kind, cta: "Open in Workbook" };
}

/** The Workbook tab that holds this item's work. */
function workbookTab({ type, label, eventId, rowId }: TimelineItem) {
  if (rowId === "due:quiz") return "quizzes";
  if (rowId === "due:assignment") return "assignments";
  // D79: a planner practice-set block opens that course's practice set
  const practice = /^Practice set: ([A-Z]{2,5}\d{3}[A-Z]?)/.exec(label);
  if (practice) return `practice&course=${practice[1]}${eventId ? `&block=${encodeURIComponent(eventId)}` : ""}`;
  if (/^Capstone/i.test(label)) return "assignments";
  if (/-sem/i.test(label)) return "exams";
  if (type !== "topic" && /quiz|check/i.test(label)) return "quizzes";
  if (type !== "topic" && /lab|sheet|report/i.test(label)) return "assignments";
  return "notes";
}

export function DetailsDrawer({ item, row, onClose, onChanged }: { item: TimelineItem; row: TimelineRow; onClose: () => void; onChanged: () => void }) {
  // Only one-off events the student owns, and Buddy's study blocks, can be moved; classes and exams are fixed. A
  // skill's bar stands for several study blocks: "Move dates" lists them and each one moves on its own.
  type Target = { eventId: string; version: number; start: string; end: string };
  const own: Target | null = item.eventId && item.version ? { eventId: item.eventId, version: item.version, start: item.start, end: item.until ?? item.end ?? item.start } : null;
  const blocks = item.blocks ?? [];
  const [moving, setMoving] = useState<Target | null>(null);
  const [picking, setPicking] = useState(false);
  const movable = Boolean(own) || blocks.length > 0;
  function startMove() {
    if (own) setMoving(own);
    else if (blocks.length === 1) setMoving(blocks[0]);
    else if (blocks.length) setPicking(true);
  }
  const { progress } = item;
  const renamable = Boolean(own) && item.own;
  const [title, setTitle] = useState(item.label);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  async function change(body: object, done: string) {
    setBusy(true);
    try {
      const r = await api<Written>(`/api/timeline/events/${encodeURIComponent(item.eventId!)}`, { method: "PATCH", body: JSON.stringify({ version: item.version, ...body }) });
      onClose();
      afterWrite(done, r, onChanged);
    } catch (e) {
      notify(e instanceof ApiError && e.detail ? e.detail : "Couldn't reach the calendar.");
    } finally {
      setBusy(false);
    }
  }
  const tab = workbookTab(item);
  const { kind, cta } = kindOf(item, tab.split("&")[0]);
  const clock = item.start.slice(11, 16);
  const facts = item.end
    ? [["Starts", formatDay(dayIndex(item.start))], ["Ends", formatDay(dayIndex(item.end))]]
    : [[kind === "Assignment" || kind === "Scheduled quiz" ? "Due" : "Date", formatDay(dayIndex(item.start))],
      ["Time", clock === "00:00" ? "All day" : item.until ? `${clock} to ${item.until.slice(11, 16)}` : clock]];
  const videos = item.contents.filter((c) => c.url);
  // a line the tip below already says is not repeated
  const lines = item.contents.filter((c) => !c.url && c.title !== item.buddyTip);
  // a term's course bar is named after the course, not the term
  const heading = item.id.startsWith("plan:") ? row.name : item.label;
  const course = row.courseCode ? `${row.courseCode} · ${row.name}` : row.name;
  return (
    <dialog ref={(el) => { if (el && !el.open) el.showModal(); }} aria-label={heading} onKeyDown={trap}
      onCancel={(e) => { e.preventDefault(); onClose(); }} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      className="m-auto max-h-[calc(100dvh-64px)] w-[min(860px,calc(100vw-64px))] overflow-hidden rounded-[20px] bg-surface p-0 text-text shadow-[0_24px_64px_rgba(0,0,0,0.28)] backdrop:bg-ink/45">
      <div className="flex max-h-[calc(100dvh-64px)] flex-col">
        <div className="flex items-start gap-3 px-7 pt-6 pb-4">
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <span className={cn("self-start rounded-full px-2.5 py-[3px] text-[11px] font-bold", progress === 100 ? "bg-ink text-white" : "bg-fill text-sub")}>{kind}</span>
            <h2 className="text-2xl leading-tight font-bold tracking-[-0.01em] text-ink">{heading}</h2>
            <p className="text-sm text-muted">{heading === row.name ? `${row.courseCode} · ${item.label}` : course}</p>
          </div>
          <button type="button" aria-label="Close" onClick={onClose} className="grid size-[34px] shrink-0 place-items-center rounded-full border border-line-strong text-sub hover:bg-fill"><X aria-hidden className="size-3.5" /></button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-auto px-7 pt-1 pb-6">
          {picking && !moving && (
            <div className="grid gap-2 rounded-xl border border-line p-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold">Which study block?</h3>
                <button type="button" className="text-xs font-bold text-muted hover:text-ink" onClick={() => setPicking(false)}>Cancel</button>
              </div>
              <ul className="grid gap-1.5">
                {blocks.map((b) => (
                  <li key={b.eventId}>
                    <button type="button" onClick={() => setMoving(b)}
                      className="flex w-full items-center gap-2.5 rounded-[10px] border border-line px-3 py-2 text-left text-sm hover:bg-fill">
                      <span className="min-w-0 flex-1 truncate">{b.title}</span>
                      <span className="shrink-0 text-xs text-muted">{formatDay(dayIndex(b.start))}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {moving && (
            <MoveEventForm key={moving.eventId} eventId={moving.eventId} version={moving.version} start={new Date(moving.start)} end={new Date(moving.end)}
              onCancel={() => setMoving(null)}
              onDone={(r) => { onClose(); afterWrite(item.studyBlock || blocks.length ? "Moved. Polaris will keep this block where you put it." : "Moved.", r, onChanged); }} />
          )}
          {renamable && (
            <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); void change({ action: "rename", title }, "Renamed."); }}>
              <input aria-label="Title" value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 text-sm" />
              <Button type="submit" size="sm" variant="secondary" disabled={busy || !title.trim() || title.trim() === item.label}>Rename</Button>
              <Button type="button" size="sm" variant="ghost" disabled={busy}
                onClick={() => (confirming ? void change({ action: "delete" }, "Deleted.") : setConfirming(true))}>
                {confirming ? "Press again to delete" : "Delete"}
              </Button>
            </form>
          )}
          <dl className="grid grid-cols-[1fr_1fr_1.4fr] gap-2.5">
            {facts.map(([label, value]) => (
              <div key={label} className="rounded-xl bg-fill px-3.5 py-3">
                <dt className="text-xs text-muted">{label}</dt>
                <dd className="text-base font-bold">{value}</dd>
              </div>
            ))}
            <div className="flex flex-col justify-center gap-2 rounded-xl bg-fill px-3.5 py-3">
              <div className="flex justify-between text-xs">
                <dt className="text-muted">Progress</dt>
                <dd className="text-[13px] font-bold">{progress === 100 ? "Done" : progress > 0 ? `${progress}% done` : "Not started"}</dd>
              </div>
              <ProgressBar value={progress} label="Progress" className="h-3! rounded-md! border border-line bar-stripes [&>div]:rounded-none" />
            </div>
          </dl>
          {item.studyBlock && item.topicId && <MaterialPicker topicId={item.topicId} />}
          {videos.length > 0 && (
            <div className="flex flex-col gap-3">
              <h3 className="text-sm font-bold text-ink">Lectures for this block</h3>
              <ul className="grid grid-cols-2 gap-3.5 sm:grid-cols-3">
                {videos.map((c, i) => (
                  <li key={`${i}:${c.title}`}>
                    <a href={c.url} target="_blank" rel="noopener noreferrer" aria-label={`Watch lecture: ${c.title} (opens in a new tab)`}
                      className="flex aspect-square flex-col overflow-hidden rounded-2xl border border-line text-ink hover:shadow-[0_8px_24px_rgba(0,0,0,0.14)]">
                      <span aria-hidden className="relative grid min-h-0 flex-1 place-items-center bg-[linear-gradient(135deg,#7479dd,#4e53be)]">
                        <span className="absolute top-2.5 left-2.5 rounded-full bg-white px-2.5 py-1 text-[11px] font-bold">{c.done ? "Done" : c.meta}</span>
                        <CirclePlay className="size-14 text-white" />
                      </span>
                      <span className="truncate px-3 py-2 text-[13px] font-bold">{c.title}</span>
                    </a>
                  </li>
                ))}
              </ul>
              <p className="text-xs text-muted">Each one opens in a new tab, outside {APP_NAME}.</p>
            </div>
          )}
          {lines.length > 0 && (
            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-bold text-ink">What&apos;s in it</h3>
              <ul className="flex flex-col gap-2">
                {lines.map((c, i) => (
                  <li key={`${i}:${c.title}`} className="flex items-center gap-2.5 rounded-[10px] border border-line px-3 py-2.5 text-sm">
                    <span aria-hidden className={cn("size-2.5 shrink-0 rounded-[3px]", c.done ? "bg-text" : "border-[1.5px] border-faint")} />
                    <span className="flex-1">{c.title}<span className="sr-only">{c.done ? " (done)" : ""}</span></span>
                    <span className="text-xs text-muted">{c.meta}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {item.buddyTip && (
            <p className="rounded-xl bg-fill p-3.5 text-sm leading-snug">
              <b>{ASSISTANT_NAME}:</b> {item.buddyTip}
            </p>
          )}
        </div>
        <div className="flex gap-2.5 border-t border-fill px-7 py-4">
          <Button variant="secondary" className="flex-1" onClick={onClose}>Close</Button>
          {movable && <Button variant="secondary" className="flex-1" disabled={!!moving || picking} onClick={startMove}>Move dates</Button>}
          <Link href={`${ROUTES.workbook}?tab=${tab}`} className={buttonClass({ variant: "accent", className: "flex-[1.4]" })}><span className="link-draw">{cta}</span></Link>
        </div>
      </div>
    </dialog>
  );
}
