"use client";

import { AlignJustify, ChevronDown, Filter, Plus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { InlineAlert } from "@/components/ui/alert";
import { Button, buttonClass } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import { HeaderTools } from "../shared/header-tools";
import { courseColourOf } from "@/lib/palette";
import { Async, dropParam } from "../shared/async";
import { CountPill, Panel, tintOf } from "../shared/ui";
import type { QuizzesData } from "../types";
import type { TabViewProps } from "../workbook";
import { MODES, ModeChip, type Mode } from "./mode-chip";
import { QuizList } from "./quiz-list";
import { ResultDrawer } from "./result-drawer";
import { SuggestedQuizzes } from "./suggested-quizzes";
import { TodoDrawer } from "./todo-drawer";

export function QuizzesTab({ onNew }: TabViewProps) {
  return <Async<QuizzesData> path="/api/quizzes">{(data, _set, retry) => <Quizzes {...data} reload={retry} onNew={onNew} />}</Async>;
}

const count = (n: number) => `${n} ${n === 1 ? "quiz" : "quizzes"}`;

function Quizzes({ weeks, courses, quizzes, reload, onNew }: QuizzesData & { reload: () => void; onNew: () => void }) {
  const [openId, setOpenId] = useState(useSearchParams().get("open"));
  const [mode, setMode] = useState<Mode | "all">("all");
  const open = quizzes.find((q) => q.id === openId);
  const close = () => { setOpenId(null); dropParam("open"); };
  const toggle = (id: string) => setOpenId(id === openId ? null : id);
  // "Warm up first": another quiz of the same course, else the latest one already taken.
  const others = quizzes.filter((q) => q.courseCode === open?.courseCode && q.id !== open.id);
  const practice = others.find((q) => q.status === "todo" && q.kind === "quiz") ?? others.find((q) => q.status === "taken");

  // Every quiz is multiple choice, so the other modes have none.
  const shown = mode === "all" || mode === "objective" ? quizzes : [];
  const upcoming = shown.filter((q) => q.status === "todo");
  const past = shown.filter((q) => q.status === "taken");
  const pastWeeks = [...weeks].reverse()
    .map((w) => ({ key: String(w.n), label: `Week ${w.n}`, range: w.range, quizzes: past.filter((q) => q.week === w.n).reverse() }))
    .filter((g) => g.quizzes.length);
  // Course codes are set in the deep shade of the course's colour.
  const inkOf = (code: string) => tintOf(courseColourOf(code, courses.map((c) => c.code))).ink;
  const none = (text: string) => (
    <p className="px-2 py-6 text-sm text-muted">
      {mode === "all" || mode === "objective" ? text
        : mode === "teachback" ? "No teach-back quizzes of your own yet. Try the sample below."
        : `${MODES[mode].label} quizzes are not available yet.`}
    </p>
  );

  return (
    <div className="fade-in grid min-w-0 gap-5">
      <HeaderTools><ModeFilter value={mode} onChange={setMode} total={quizzes.length} /></HeaderTools>
      {openId?.startsWith("sess-") && !open && <InlineAlert tone="info" title="That quiz result isn’t in your list">Pick one from your past quizzes below.</InlineAlert>}
      {(mode === "all" || mode === "objective") && <SuggestedQuizzes onAccepted={reload} />}
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Panel title="Upcoming" aside="In the order they are scheduled" action={<span className="flex items-center gap-2"><CountPill>{count(upcoming.length)}</CountPill>
          <Button variant="accent" size="sm" onClick={onNew}><Plus aria-hidden className="size-4" />New quiz</Button></span>} bodyClassName="max-h-[560px] overflow-y-auto overscroll-contain px-5 pt-1 pb-3.5">
          {upcoming.length ? (<>
            <p className="px-1.5 pt-1 pb-0.5 text-[13px] text-muted">Questions are written when you open a quiz.</p>
            <QuizList caption="Upcoming quizzes" groups={[{ key: "todo", quizzes: upcoming }]} inkOf={inkOf}
              openId={openId} nowId={(upcoming.find((q) => q.availability === "Ready now") ?? upcoming[0])?.id} onToggle={toggle} />
          </>) : none("No quizzes to take yet.")}
        </Panel>
        <Panel title="Past quizzes" aside="Latest first" action={<CountPill>{count(past.length)}</CountPill>} bodyClassName="max-h-[560px] overflow-y-auto overscroll-contain px-5 pt-1 pb-3.5">
          {past.length ? (
            <QuizList caption="Past quizzes" groups={pastWeeks} inkOf={inkOf} openId={openId} onToggle={toggle} />
          ) : none("No quizzes taken yet.")}
        </Panel>
      </div>
      {(mode === "all" || mode === "teachback") && (
        <details className="group scroll-mb-4 rounded-2xl border border-[#e6e6e6] bg-surface"
          // it sits at the foot of the page: bring what it opens into view
          onToggle={(e) => { if (e.currentTarget.open) e.currentTarget.scrollIntoView({ behavior: "smooth", block: "nearest" }); }}>
          <summary className="flex cursor-pointer list-none items-center gap-2 px-5 py-4 text-[15px] font-extrabold text-ink [&::-webkit-details-marker]:hidden">
            Teach-back: explain a course out loud
            <ChevronDown aria-hidden className="ml-auto size-4 transition-transform group-open:rotate-180" />
          </summary>
          <div className="flex flex-wrap items-center gap-3 px-5 pb-4">
            <span className="w-full text-[13px] text-muted">Polaris writes 3 questions for the course, reads them out, and checks your answer against the key ideas. Not part of your record.</span>
            <ModeChip mode="teachback" />
            {/* questions come from the assessment engine (open short_text items), not a fixed list */}
            {courses.length ? courses.map((c) => (
              <Link key={c.code} href={`/quiz/teachback/t-${c.code}`} className={buttonClass({ variant: "secondary", size: "sm" })}
                style={{ color: inkOf(c.code) }}>{c.code}</Link>
            )) : <p className="text-sm text-sub">No courses this semester to explain yet.</p>}
          </div>
        </details>
      )}
      {open?.status === "todo" && <TodoDrawer key={open.id} quiz={open} practiceId={practice?.id ?? open.id} onClose={close} />}
      {open?.status === "taken" && <ResultDrawer key={open.id} quiz={open} onClose={close} />}
    </div>
  );
}

/** "Filter by mode": a button that opens a small menu of the modes, each with its quiz count. */
function ModeFilter({ value, onChange, total }: { value: Mode | "all"; onChange: (mode: Mode | "all") => void; total: number }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  const options: { id: Mode | "all"; label: string; hint: string; Icon: typeof Filter; n: number }[] = [
    { id: "all", label: "All modes", hint: "Every quiz", Icon: AlignJustify, n: total },
    ...(Object.keys(MODES) as Mode[]).map((id) => ({ id, label: MODES[id].label, hint: MODES[id].hint, Icon: MODES[id].Icon, n: id === "objective" ? total : 0 })),
  ];
  return (
    <div ref={box} className="relative">
      <button type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex h-9 items-center gap-2 rounded-full border border-line-strong bg-surface pr-3 pl-3 text-sm font-bold whitespace-nowrap text-text hover:border-disabled hover:bg-fill">
        <Filter aria-hidden className="size-4" />{options.find((o) => o.id === value)?.label}<ChevronDown aria-hidden className="size-3.5" />
      </button>
      {open && (
        <div role="menu" aria-label="Filter by mode" className="absolute top-11 right-0 z-40 w-max min-w-[260px] rounded-[14px] border border-[#e6e6e6] bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.14)]">
          <b className="block px-2 pt-1.5 pb-2 text-[13px] text-sub">Filter by mode</b>
          {options.map(({ id, label, hint, Icon, n }) => (
            <button key={id} type="button" role="menuitemradio" aria-checked={id === value} data-no-motion
              onClick={() => { onChange(id); setOpen(false); }}
              className={cn("flex w-full items-center gap-3 rounded-[10px] py-1.5 pr-2.5 pl-2 text-left hover:bg-fill", id === value && "bg-fill")}>
              <span className={cn("grid size-8 shrink-0 place-items-center rounded-[9px] text-ink", id === value ? "bg-surface shadow-[inset_0_0_0_1px_#dadada]" : "bg-fill")}>
                <Icon aria-hidden className="size-4" />
              </span>
              <span className="mr-auto grid min-w-0">
                <b className="text-sm text-ink">{label}</b>
                <span className="text-xs whitespace-nowrap text-muted">{hint}</span>
              </span>
              <span className={cn("rounded-full px-[7px] py-px text-[12px] font-bold", id === value ? "bg-ink text-white" : "bg-[#ebebeb] text-sub")}>{n}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
