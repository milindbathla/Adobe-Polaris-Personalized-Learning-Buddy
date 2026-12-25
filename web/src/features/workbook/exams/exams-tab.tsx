"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { EmptyState } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { courseColourOf } from "@/lib/palette";
import { SubjectFilter, tintOf } from "../shared/ui";
import { Async, countsChanged, dropParam } from "../shared/async";
import type { ExamDetail, QuizzesData } from "../types";
import { ExamCalendar } from "./calendar";
import { ExamDrawer } from "./exam-drawer";
import { ExamRow } from "./exam-row";
import { NextExam } from "./next-exam";
import type { TabViewProps } from "../workbook";

export function ExamsTab({ creating, onCreated }: TabViewProps) {
  return (
    <>
      {creating && <AddExam onDone={onCreated} />}
      <Async<ExamDetail[]> path="/api/workbook/exams">{(exams, _set, retry) => <Exams exams={exams} reload={retry} />}</Async>
    </>
  );
}

/** WORK-026: an exam on the calendar; it is also a short-term goal, so the planner schedules its topics before the date (D186). */
function AddExam({ onDone }: { onDone: (changed: boolean) => void }) {
  const courses = (useApi<QuizzesData>("/api/quizzes").data?.courses ?? []).filter((c) => c.code !== "SKILLS");
  const [f, setF] = useState({ title: "", course: "", date: "", from: "09:00", to: "12:00" });
  const [pending, setPending] = useState(false);
  const zone = () => { const m = -new Date().getTimezoneOffset(); return `${m >= 0 ? "+" : "-"}${String(Math.floor(Math.abs(m) / 60)).padStart(2, "0")}:${String(Math.abs(m) % 60).padStart(2, "0")}`; };
  async function save() {
    setPending(true);
    try {
      await api("/api/workbook/exams", { method: "POST", body: JSON.stringify({
        title: f.title, courseCode: f.course || undefined, start: `${f.date}T${f.from}:00${zone()}`, end: `${f.date}T${f.to}:00${zone()}`,
      }) });
      toast.success("Exam added. Its topics are now in your plan before the date.");
      onDone(true);
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The exam couldn’t be added.");
      setPending(false);
    }
  }
  const input = "h-10 rounded-xl border border-line bg-surface px-3 text-sm";
  const today = new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD, local
  const problem = f.date && f.date < today ? "The date has passed." : f.from && f.to && f.to <= f.from ? "“To” must be later than “From”." : "";
  const incomplete = pending || !f.title.trim() || !f.date || !f.from || !f.to || !!problem;
  return (
    <Drawer title="Add exam" subtitle="It goes on your calendar as a fixed event, with a week to prepare." onClose={() => { if (!f.title.trim() || window.confirm("Discard this exam?")) onDone(false); }}
      footer={<Button disabled={incomplete} onClick={() => void save()}>{pending ? "Adding…" : "Add exam"}</Button>}>
      <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); if (!incomplete) void save(); }}>
        <button type="submit" hidden />{/* lets Enter add the exam */}
        <label className="grid gap-1 text-xs font-bold text-muted">Name
          <input className={input} value={f.title} maxLength={120} placeholder="e.g. CHE311 end-sem" onChange={(e) => setF({ ...f, title: e.target.value })} />
        </label>
        <label className="grid gap-1 text-xs font-bold text-muted">Course
          <select className={input} value={f.course} onChange={(e) => setF({ ...f, course: e.target.value })}>
            <option value="">Not a course exam</option>
            {courses.map((c) => <option key={c.code} value={c.code}>{c.code} · {c.name}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs font-bold text-muted">Date
          <input type="date" min={today} className={input} value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} />
        </label>
        <div className="grid grid-cols-2 gap-3">
          <label className="grid gap-1 text-xs font-bold text-muted">From<input type="time" className={input} value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></label>
          <label className="grid gap-1 text-xs font-bold text-muted">To<input type="time" className={input} value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></label>
        </div>
        {problem && <p role="alert" className="text-xs text-red">{problem}</p>}
      </form>
    </Drawer>
  );
}

function Exams({ exams, reload }: { exams: ExamDetail[]; reload: () => void }) {
  const [openId, setOpenId] = useState(useSearchParams().get("open"));
  const [pickedId, setPickedId] = useState<string | null>(openId);
  // Course colours follow the position in the backend's course list; anything else (whole-term exams) is teal.
  const courses = useApi<QuizzesData>("/api/quizzes").data?.courses ?? [];
  const [subject, setSubject] = useState("");
  const tintFor = (code: string) => tintOf(courseColourOf(code, courses.map((c) => c.code)));
  if (!exams.length) return <EmptyState title="No exams scheduled" hint="Use “Add exam” to put one on your calendar." />;

  const sorted = [...exams].sort((a, b) => a.at.localeCompare(b.at));
  const open = sorted.find((e) => e.id === openId);
  const picked = sorted.find((e) => e.id === pickedId) ?? sorted[0];
  const pick = (id: string) => {
    setPickedId(id);
    requestAnimationFrame(() => document.getElementById(`exam-${id}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  };
  const toggle = (id: string) => { setOpenId(id === openId ? null : id); setPickedId(id); };

  return (
    <div className="fade-in grid grid-cols-[minmax(0,1fr)] gap-4">
      <div className="grid items-stretch gap-4 lg:grid-cols-3">
        <ExamCalendar exams={sorted} tintOf={tintFor} selectedId={picked.id} onSelect={pick} />
        <NextExam exam={picked} isNext={picked === sorted[0]} tint={tintFor(picked.courseCode)} />
      </div>
      <div className="mt-2 flex flex-wrap items-baseline gap-2">
        <h2 className="text-[21px] font-extrabold text-ink">All upcoming exams</h2>
        <span className="text-[15px] text-muted">(tap an exam to open its plan)</span>
        <SubjectFilter codes={sorted.map((e) => (e.courseCode === "TERM" ? "Whole term" : e.courseCode))} value={subject} onChange={setSubject} />
      </div>
      <section className="overflow-x-auto rounded-2xl border border-[#e6e6e6] bg-surface px-5 py-3.5">
        <div className="grid min-w-[760px] grid-cols-[minmax(0,1fr)] gap-2.5">
          {sorted.filter((e) => !subject || (e.courseCode === "TERM" ? "Whole term" : e.courseCode) === subject).map((e) => (
            <ExamRow key={e.id} exam={e} next={e === sorted[0]} selected={e.id === openId} picked={e.id === picked.id} tint={tintFor(e.courseCode)} onClick={() => toggle(e.id)} />
          ))}
        </div>
      </section>
      {open && <ExamDrawer key={open.id} exam={open} onChanged={() => { setOpenId(null); dropParam("open"); countsChanged(); reload(); }} onClose={() => { setOpenId(null); dropParam("open"); }} />}
    </div>
  );
}
