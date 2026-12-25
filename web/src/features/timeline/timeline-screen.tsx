"use client";

import { ChevronLeft, ChevronRight, LocateFixed, Minus, Pencil, Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { Card } from "@/components/ui/card";
import { Segmented } from "@/components/ui/segmented";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { Button } from "@/components/ui/button";
import { notify } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { useNow } from "@/hooks/use-now";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ASSISTANT_NAME, DEMO_NOW, ROUTES } from "@/lib/constants";
import type { User } from "@/types/core";
import { AddAssignmentDialog, AddExamDialog } from "./add-forms";
import { AddMenu, type AddKind } from "./add-menu";
import { ClassSchedule, coursesWithoutClasses, type Classes } from "./class-schedule";
import { DetailsDrawer } from "./details-drawer";
import { AddEventDialog, afterWrite, type Written } from "./event-form";
import { Gantt, MAX_ZOOM, MIN_ZOOM, type Closed } from "./gantt";
import { dayIndex, formatDay, isoAt, MIN_OFFSET, viewRange, type View } from "./timeline-math";
import type { TimelineItem, TimelineResponse } from "./types";
import { changes, daysIn, runs } from "./unavailable";

const VIEWS: { value: View; label: string }[] = [
  { value: "day", label: "Day" },
  { value: "week", label: "Week" },
  { value: "month", label: "Month" },
  { value: "semester", label: "Semester" },
  { value: "year", label: "Year" },
];

const WHITE = "flex h-[34px] items-center gap-1.5 rounded-full border border-line-strong bg-surface pr-3.5 pl-3 text-[13px] font-bold whitespace-nowrap text-ink hover:bg-fill";

const ZOOM = "grid size-7 place-items-center rounded-full text-ink hover:bg-hover aria-disabled:opacity-35";

/** `classes`: show the class schedule editor in place of the chart. `add`: arrive with the add menu open. */
export function TimelineScreen({ classes, add }: { classes: boolean; add: boolean }) {
  const router = useRouter();
  const { data, error, loading, retry } = useApi<TimelineResponse>("/api/timeline");
  const { data: user } = useApi<User>("/api/me");
  const { data: timetable } = useApi<Classes>("/api/timeline/classes");
  const missing = timetable ? coursesWithoutClasses(timetable).length : 0;
  // `at`: where the chart was last told to go; `visible`: where scrolling has taken it.
  const [at, setAt] = useState<{ view: View; offset: number; n: number }>({ view: "week", offset: 0, n: 0 });
  const [visible, setVisible] = useState(0);
  const [closed, setClosed] = useState<Closed>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [menu, setMenu] = useState(add);
  const [adding, setAdding] = useState<Exclude<AddKind, "class"> | null>(null);
  const [zoom, setZoom] = useState(1);
  const zoomBy = (f: number) => setZoom((z) => Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, z * f)));
  // Edit mode keeps the marked days here until "Done", so the plan is rebuilt once and not on every click.
  const [marked, setMarked] = useState<Set<number> | null>(null);
  const [saving, setSaving] = useState(false);
  const now = useNow();
  const today = Math.floor(dayIndex(now));
  const blocks = useMemo(() => runs(marked ?? (data?.blocked ?? []).flatMap(daysIn)), [marked, data]);

  /** One calendar write at a time: the replan behind it can take two minutes. */
  async function write(path: string, body: object, done: string, method = "POST") {
    if (saving) return notify("Still saving the last change.");
    setSaving(true);
    notify("Saving, then replanning your study time. This can take up to two minutes.");
    try {
      afterWrite(done, await api<Written>(path, { method, body: JSON.stringify(body) }), added);
      return true;
    } catch (e) {
      notify(e instanceof ApiError && e.detail ? e.detail : "Couldn't reach the calendar.");
      retry();
      return false;
    } finally {
      setSaving(false);
    }
  }

  const instant = (iso: string) => new Date(iso).toISOString();
  const timesOf = (i: TimelineItem) => ({ start: instant(i.start), end: instant(i.until ?? i.end!) });

  /** A dragged block keeps its time of day and length. */
  function move(item: TimelineItem, day: number) {
    const from = Math.floor(dayIndex(item.start));
    if (day === from) return;
    if (day < today) return notify("That day has passed.");
    if (blocks.some((b) => day >= b.from && day < b.to)) return notify("You marked that day as not studying.");
    const at = (iso: string) => instant(isoAt(day + dayIndex(iso) - from));
    if (new Date(at(item.start)) < new Date(now)) return notify("That time has passed.");
    void write(`/api/timeline/events/${encodeURIComponent(item.eventId!)}`,
      { action: "move", version: item.version, start: at(item.start), end: at(item.until ?? item.end!) },
      `${item.label} moved to ${formatDay(day)}.`, "PATCH");
  }

  function swap(a: TimelineItem, b: TimelineItem) {
    void write("/api/timeline/swap", { moves: [
      { eventId: a.eventId, version: a.version, ...timesOf(b) },
      { eventId: b.eventId, version: b.version, ...timesOf(a) },
    ] }, `${a.label} and ${b.label} swapped.`);
  }

  function edit() {
    setSelected(null);
    setMarked(new Set((data?.blocked ?? []).flatMap(daysIn)));
  }

  function toggleDays(days: number[]) {
    setMarked((old) => {
      const next = new Set(old);
      // days marked by something this page cannot remove stay marked
      const fixed = new Set((data?.blocked ?? []).filter((b) => !b.removable).flatMap(daysIn));
      const all = days.every((d) => next.has(d));
      for (const d of days) {
        if (!all) next.add(d);
        else if (!fixed.has(d)) next.delete(d);
      }
      return next;
    });
  }

  async function finish() {
    const change = changes(data!.blocked, marked!, today);
    if (!change.add.length && !change.remove.length) return setMarked(null);
    if (await write("/api/timeline/unavailable", change, "Your study days are saved.")) setMarked(null);
  }

  const unit = viewRange(at.view, visible, DEMO_NOW);
  const label = at.view === "semester" && user ? `Semester ${user.semester + visible} · ${unit.label.split(" · ")[1]}` : unit.label;
  const item = data?.items.find((i) => i.id === selected);
  const row = data?.rows.find((r) => r.id === item?.rowId);

  function go(offset: number, view = at.view) {
    if (view !== at.view) setZoom(1);
    setAt((a) => ({ view, offset, n: a.n + 1 }));
    setVisible(offset);
    setSelected(null);
  }

  function openMenu(next: boolean) {
    setMenu(next);
    // so a reload does not open it again
    if (!next && add) router.replace(ROUTES.timeline, { scroll: false });
  }

  function pick(kind: AddKind) {
    if (kind === "slots") { setMenu(false); router.push(ROUTES.schedule); return; }
    if (kind === "class") { setMenu(false); router.push(`${ROUTES.timeline}?tab=classes`); return; }
    openMenu(false);
    setAdding(kind);
  }

  /** After a change: reload the chart, and tell the cards that read the same data. */
  function added() {
    setAdding(null);
    retry();
    window.dispatchEvent(new Event("buddy:changed"));
  }

  const step = "grid size-[22px] place-items-center rounded-full text-sub hover:bg-hover aria-disabled:opacity-30";

  return (
    <div className="rise flex flex-col gap-4">
      <h1 className="sr-only">Timeline</h1>
      <Card aria-labelledby="timeline-heading" className="flex flex-col gap-4 border-hover!">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="timeline-heading" className="mr-auto text-xl font-extrabold">{classes ? "Class schedule" : "Your timeline"}</h2>
        {!classes && (
          <>
            <div className="flex h-[34px] items-center gap-1 rounded-full border border-line-strong bg-surface px-1.5 text-[13px] font-bold whitespace-nowrap">
              <button type="button" aria-label="Previous" className={step} aria-disabled={visible <= MIN_OFFSET[at.view]}
                onClick={() => visible > MIN_OFFSET[at.view] && go(visible - 1)}>
                <ChevronLeft aria-hidden className="size-3.5" />
              </button>
              <span aria-live="polite">{label}</span>
              <button type="button" aria-label="Next" className={step} onClick={() => go(visible + 1)}>
                <ChevronRight aria-hidden className="size-3.5" />
              </button>
            </div>
            <button type="button" onClick={() => go(0)} className={WHITE}>
              <LocateFixed aria-hidden className="size-[18px]" />Jump to now
            </button>
            <div className="flex flex-wrap items-center gap-2.5">
              <div role="group" aria-label="Zoom" className="flex h-[34px] items-center gap-0.5 rounded-full border border-line-strong bg-surface px-1">
                <button type="button" aria-label="Zoom out" className={ZOOM} aria-disabled={zoom <= MIN_ZOOM} onClick={() => zoomBy(0.8)}><Minus aria-hidden className="size-4" /></button>
                <button type="button" aria-label="Reset zoom" title="Reset zoom" className="h-7 min-w-12 rounded-full px-1 text-[13px] font-bold tabular-nums hover:bg-hover" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button>
                <button type="button" aria-label="Zoom in" className={ZOOM} aria-disabled={zoom >= MAX_ZOOM} onClick={() => zoomBy(1.25)}><Plus aria-hidden className="size-4" /></button>
              </div>
              <Segmented label="View" options={VIEWS} value={at.view} onChange={(v) => go(0, v)} />
              <button type="button" aria-pressed={marked !== null} className={cn(WHITE, marked && "border-accent! text-accent!")}
                onClick={() => (marked ? setMarked(null) : data && edit())}>
                <Pencil aria-hidden className="size-4" />Edit timeline
              </button>
              <AddMenu open={menu} onOpenChange={openMenu} onPick={pick}
                classNote={missing ? `${missing} of ${timetable!.courses.length} courses have no class times` : undefined} />
            </div>
          </>
        )}
      </div>

      {!classes && marked && data && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-2xl border-[1.5px] border-accent bg-surface px-4 py-3.5">
          <div className="flex min-w-[220px] flex-[1_1_260px] flex-col gap-0.5">
            <b className="text-base text-ink">Edit timeline</b>
            <span className="text-[13px] text-sub">
              {at.view === "year" ? "Switch to Day, Week, Month or Semester view to edit."
                : "Click a day (a week in Month and Semester view) to mark it as not studying, and again to take it back. Done saves and replans; classes and exams stay where they are."}
            </span>
          </div>
          <span className="text-[13px] font-semibold text-sub">{[...marked].filter((d) => d >= today).length} days marked from today</span>
          <Button variant="secondary" size="sm" disabled={saving} onClick={() => setMarked(new Set((data.blocked).filter((b) => !b.removable).flatMap(daysIn)))}>Clear all</Button>
          <Button variant="secondary" size="sm" disabled={saving} onClick={() => setMarked(null)}>Cancel</Button>
          <Button variant="accent" size="sm" disabled={saving} onClick={() => void finish()}>{saving ? "Saving…" : "Done"}</Button>
        </div>
      )}

      {classes ? <ClassSchedule /> : <>
        {loading && <LoadingState label="Loading timeline…" />}
        {error && <ErrorState message={error} onRetry={retry} />}
        {data && data.rows.length === 0 && <EmptyState title="Your timeline is empty" hint={`Ask ${ASSISTANT_NAME} to plan your semester.`} />}
        {data && data.rows.length > 0 && (
          <Gantt
            data={data}
            at={at}
            closed={closed}
            selected={selected}
            zoom={zoom}
            onZoom={zoomBy}
            blocks={blocks}
            editing={marked !== null}
            onToggleDays={toggleDays}
            onMove={move}
            onSwap={swap}
            onVisible={setVisible}
            onToggleGroup={(g) => { setClosed((c) => ({ ...c, [g]: !c[g] })); setSelected(null); }}
            onSelect={setSelected}
          />
        )}
      </>}
      </Card>
      {/* "contents": the page's rise-in does not delay these overlays. */}
      <div className="contents">
        {item && row && <DetailsDrawer key={item.id} item={item} row={row} onClose={() => setSelected(null)} onChanged={retry} />}
        {adding === "event" && <AddEventDialog onCancel={() => setAdding(null)} onDone={(r) => { setAdding(null); afterWrite("Added to your timeline.", r, retry); }} />}
        {adding === "exam" && <AddExamDialog onCancel={() => setAdding(null)} onDone={added} />}
        {adding === "assignment" && <AddAssignmentDialog onCancel={() => setAdding(null)} onDone={added} />}
      </div>
    </div>
  );
}
