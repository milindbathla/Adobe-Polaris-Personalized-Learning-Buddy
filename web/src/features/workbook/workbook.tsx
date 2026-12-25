"use client";

import { BANNER } from "@/components/shell/banner";
import { Plus } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { buttonClass } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { APP_NAME, ROUTES } from "@/lib/constants";
import { AssignmentsTab } from "./assignments/assignments-tab";
import { dropParam } from "./shared/async";
import { ExamsTab } from "./exams/exams-tab";
import { CHANGED, useNewFlashcardCount } from "./flashcards/deck-style";
import { FlashcardsTab } from "./flashcards/flashcards-tab";
import { AddNotesButton, leaveNotes, NotesTab } from "./notes/notes-tab";
import { PracticeTab } from "./practice/practice-tab";
import { NewQuizDrawer } from "./quizzes/new-quiz-drawer";
import { QuizzesTab } from "./quizzes/quizzes-tab";
import { TOOLS_ID } from "./shared/header-tools";
import type { WorkbookCounts } from "./types";

/** A tab's view; `creating` opens its own "add" form (the header button), `onCreated` closes it. `kind` is what the
 *  Notes tab's "Add notes" was asked for. */
export interface TabViewProps { creating: boolean; kind?: "course" | "skill"; onCreated: (changed: boolean) => void; onNew: () => void }

/** `drill` tabs sit under "Test drill"; their ids stay the `?tab=` values other pages link to. */
const TABS: { id: string; label: string; action: string; drill?: boolean; View: React.ComponentType<TabViewProps>;
  count: (c: WorkbookCounts) => string | number | null }[] = [
  { id: "notes", label: "Notes", action: "Add notes", View: NotesTab,
    count: (c) => c.notes },
  { id: "assignments", label: "Assignments", action: "Add assignment", View: AssignmentsTab,
    count: (c) => (c.assignmentsDue === null ? null : `${c.assignmentsDue} due`) },
  { id: "quizzes", label: "Quizzes", action: "New quiz", drill: true, View: QuizzesTab,
    count: (c) => c.quizzes },
  { id: "flashcards", label: "Flash cards", action: "New card", drill: true, View: FlashcardsTab,
    count: (c) => (c.cardsDue ? `${c.cardsDue} due` : null) },
  // D79: practice sets from the courses' question banks; tracked, never mastery
  { id: "practice", label: "Practice set", action: "New practice set", drill: true, View: PracticeTab,
    count: () => null },
  { id: "exams", label: "Exam prep", action: "Add exam", drill: true, View: ExamsTab,
    count: (c) => c.exams },
];

const DRILL = TABS.filter((t) => t.drill);
/** The header's three tabs; "Test drill" opens on its first view. */
const TOP = [
  ...TABS.filter((t) => !t.drill).map((t) => ({ id: t.id, label: t.label, target: t.id, count: t.count })),
  { id: "drill", label: "Test drill", target: DRILL[0].id, count: DRILL[0].count },
];

export function Workbook() {
  const router = useRouter();
  const query = useSearchParams();
  const param = query.get("tab");
  const tab = TABS.find((t) => t.id === (param === "drill" ? DRILL[0].id : param)) ?? TABS[0];
  const top = tab.drill ? "drill" : tab.id;
  const { data: counts, retry: recount } = useApi<WorkbookCounts>("/api/workbook");
  const newCards = useNewFlashcardCount();
  // Counts are read again after a change inside a tab; waits a moment so a run of card reviews asks once.
  useEffect(() => {
    let t: ReturnType<typeof setTimeout>;
    const later = () => { clearTimeout(t); t = setTimeout(recount, 1500); };
    const events = [CHANGED, "workbook:counts"];
    events.forEach((e) => window.addEventListener(e, later));
    return () => { clearTimeout(t); events.forEach((e) => window.removeEventListener(e, later)); };
  }, [recount]);
  useEffect(() => { document.title = `${tab.label} · Workbook · ${APP_NAME}`; }, [tab.label]);
  // the dashboard's "Add to-do" lands here with the box already open
  const [creating, setCreating] = useState(() => tab.id === "assignments" && query.get("add") === "assignment");
  const [version, setVersion] = useState(0);
  const [noteKind, setNoteKind] = useState<"course" | "skill">("course");
  const created = (changed: boolean) => {
    setCreating(false);
    dropParam("add"); // or a reload would open the box again
    if (changed) {
      setVersion((v) => v + 1);
      recount();
    }
  };
  // The tab highlight is one pill that glides to the chosen tab; it is placed without gliding on first paint.
  const list = useRef<HTMLDivElement>(null);
  const placed = useRef(false);
  const [pill, setPill] = useState<{ x: number; w: number; glide: boolean } | null>(null);
  useLayoutEffect(() => {
    const el = list.current;
    const active = el?.querySelector<HTMLElement>(`#tab-${top}`);
    if (!el || !active) return;
    const measure = () => {
      setPill({ x: active.offsetLeft, w: active.offsetWidth, glide: placed.current });
      placed.current = true;
      // on narrow screens the strip scrolls: keep the chosen tab in view (without moving the page)
      if (active.offsetLeft < el.scrollLeft || active.offsetLeft + active.offsetWidth > el.scrollLeft + el.clientWidth) {
        el.scrollLeft = active.offsetLeft - (el.clientWidth - active.offsetWidth) / 2;
      }
    };
    measure();
    // The count badges arrive after the first paint and widen the tabs.
    const ro = new ResizeObserver(measure);
    el.querySelectorAll('[role="tab"]').forEach((b) => ro.observe(b));
    return () => ro.disconnect();
  }, [top]);
  const select = (id: string) => {
    if (id !== tab.id && !leaveNotes()) return;
    setCreating(false);
    router.replace(`${ROUTES.workbook}?tab=${id}`, { scroll: false });
  };

  function onTabKey(e: React.KeyboardEvent<HTMLDivElement>) {
    // each of the two tab rows moves within itself
    const row = e.currentTarget.getAttribute("aria-label") === "Test drill" ? DRILL.map((t) => ({ id: t.id, target: t.id })) : TOP;
    const index = row.findIndex((t) => t.id === (row === TOP ? top : tab.id));
    const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: row.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const target = row[(next + row.length) % row.length];
    select(target.target);
    e.currentTarget.querySelector<HTMLElement>(`#tab-${target.id}`)?.focus();
  }

  return (
    <div className="rise grid grid-cols-[minmax(0,1fr)] gap-3">
      <div style={BANNER} data-banner className="-mx-8 -mt-7 flex flex-wrap items-center gap-3 px-8 pt-7 pb-2">
        <h1 className="mr-3 text-[32px] leading-[1.1] font-extrabold tracking-[-0.02em] text-ink">Workbook</h1>
        <div role="tablist" aria-label="Workbook" ref={list} onKeyDown={onTabKey} className="relative flex max-w-full overflow-x-auto rounded-full bg-[#ebebeb] p-[3px]">
          {pill && (
            <span aria-hidden className="absolute top-[3px] left-0 h-[30px] rounded-full bg-surface shadow-[0_1px_3px_rgba(0,0,0,0.14)]"
              style={{ width: pill.w, transform: `translateX(${pill.x}px)`,
                transition: pill.glide ? "transform 0.3s cubic-bezier(.2,.7,.3,1), width 0.3s cubic-bezier(.2,.7,.3,1)" : "none" }} />
          )}
          {TOP.map((t) => {
            const on = t.id === top;
            return (
              <button key={t.id} id={`tab-${t.id}`} type="button" role="tab" aria-selected={on} tabIndex={on ? 0 : -1}
                aria-controls={on ? "workbook-panel" : undefined} onClick={() => { if (!on) select(t.target); }}
                className={cn("relative flex h-[30px] items-center gap-2 rounded-full px-3.5 text-sm whitespace-nowrap",
                  on ? cn("font-bold text-ink", !pill && "bg-surface shadow-[0_1px_3px_rgba(0,0,0,0.14)]") : "text-sub hover:text-ink")}>
                {t.label}
                {t.id === "drill" && !tab.drill && newCards > 0 && <span role="img" aria-label="New flashcards" title="New flashcards to review" className="size-2 rounded-full bg-accent" />}
                {counts && t.count(counts) !== null && (
                  <span className={cn("rounded-full px-1.5 text-[12px] leading-4 font-bold",
                    t.id === "assignments" ? "bg-[#fff5f3] text-red shadow-[inset_0_0_0_1px_#ffb2a6]" : on ? "bg-ink text-white" : "bg-line-strong text-sub")}>
                    {t.count(counts)}
                  </span>
                )}
              </button>
            );
          })}
        </div>
        <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-3">
          {tab.drill && (
            <div role="tablist" aria-label="Test drill" onKeyDown={onTabKey} className="flex max-w-full overflow-x-auto rounded-full bg-[#ebebeb] p-[3px]">
              {DRILL.map((t) => {
                const on = t.id === tab.id;
                return (
                  <button key={t.id} id={`tab-${t.id}`} type="button" role="tab" aria-selected={on} tabIndex={on ? 0 : -1}
                    aria-controls={on ? "workbook-panel" : undefined} onClick={() => select(t.id)}
                    className={cn("flex h-[30px] shrink-0 items-center gap-2 rounded-full px-3.5 text-sm whitespace-nowrap",
                      on ? "bg-surface font-bold text-ink shadow-[0_1px_3px_rgba(0,0,0,0.14)]" : "text-sub hover:text-ink")}>
                    {t.label}
                    {t.id === "flashcards" && newCards > 0 && <span role="img" aria-label="New flashcards" title="New flashcards to review" className="size-2 rounded-full bg-accent" />}
                  </button>
                );
              })}
            </div>
          )}
          {/* The open tab puts its search box or filter here. */}
          <div id={TOOLS_ID} className="flex items-center gap-2 empty:hidden" />
          {tab.id === "notes" ? <AddNotesButton onPick={(k) => { if (leaveNotes()) { setNoteKind(k); setCreating(true); } }} />
          // the other drill views carry their "New" button in their own first section, as the boards do
          : (!tab.drill || tab.id === "exams") && (
            <button type="button" onClick={() => setCreating(true)}
              className={buttonClass({ variant: "accent", size: "sm", className: "h-9! pr-4! pl-3! text-sm!" })}>
              <Plus className="size-4" />{tab.action}
            </button>
          )}
        </div>
        {creating && tab.id === "quizzes" && <NewQuizDrawer onClose={() => setCreating(false)} onCreated={() => created(true)} />}
      </div>
      <div key={tab.id} role="tabpanel" id="workbook-panel" aria-labelledby={`tab-${tab.id}`} className="grid grid-cols-[minmax(0,1fr)] gap-5">
        <tab.View key={`${tab.id}:${version}`} creating={creating && tab.id !== "quizzes"} kind={noteKind} onCreated={created} onNew={() => setCreating(true)} />
      </div>
    </div>
  );
}
