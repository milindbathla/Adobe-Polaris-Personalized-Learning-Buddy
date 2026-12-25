"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { trap } from "@/components/ui/drawer";
import { notify } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import { chip, FIELD } from "./class-schedule";

/* Add exam and Add assignment, in the design of the class-time form: chips to choose, then dates and times. */

const LABEL = "grid gap-1 text-[13px] font-bold text-ink";
const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD, local
/** Local date and time to an instant with zone (the calendar refuses naive times). */
const instant = (date: string, time: string) => new Date(`${date}T${time}`).toISOString();

interface Props { onDone: () => void; onCancel: () => void }

/** This semester's courses, as chips; none chosen means it belongs to no course. */
function CourseChips({ value, onChange }: { value: string; onChange: (code: string) => void }) {
  const courses = useApi<{ courses: { code: string; title: string }[] }>("/api/timeline/classes").data?.courses ?? [];
  return (
    <div role="group" aria-label="Course" className="flex flex-wrap gap-2">
      {[...courses, { code: "", title: "Not a course" }].map((c) => (
        <button key={c.code} type="button" title={c.title} aria-pressed={value === c.code} onClick={() => onChange(c.code)} className={chip(value === c.code)}>
          {c.code || "Other"}
        </button>
      ))}
    </div>
  );
}

function FormDialog({ title, action, onSave, onDone, onCancel, children }: Props & {
  title: string; action: string; onSave: () => Promise<string>; children: React.ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      notify(await onSave(), "success");
      onDone();
    } catch (err) {
      // the form's own checks are plain Errors; an API failure shows its detail
      const own = err instanceof ApiError ? err.detail : err instanceof Error ? err.message : "";
      setError(own || "Couldn’t save. Try again.");
      setBusy(false);
    }
  }
  return (
    <dialog ref={(el) => { if (el && !el.open) el.showModal(); }} aria-label={title}
      onCancel={(e) => { e.preventDefault(); if (!busy) onCancel(); }} onKeyDown={trap}
      className="m-auto w-[min(480px,calc(100vw-32px))] rounded-2xl border border-line bg-surface p-5 text-text shadow-[0_24px_64px_rgba(0,0,0,0.28)] backdrop:bg-ink/45">
      <form onSubmit={(e) => void submit(e)} className="grid gap-3">
        <h2 className="text-base font-extrabold text-ink">{title}</h2>
        {children}
        {error && <p role="alert" className="text-[13px] font-semibold text-ink">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" size="sm" type="button" onClick={onCancel} disabled={busy}>Cancel</Button>
          <Button variant="accent" size="sm" type="submit" disabled={busy}>{busy ? "Saving…" : action}</Button>
        </div>
      </form>
    </dialog>
  );
}

/** A fixed exam on the calendar; the planner makes room to prepare for it. */
export function AddExamDialog({ onDone, onCancel }: Props) {
  const [f, setF] = useState({ course: "", title: "", date: "", start: "09:00", end: "11:00" });
  async function save() {
    if (f.end <= f.start) throw new Error("The end time must be after the start time.");
    await api("/api/workbook/exams", { method: "POST", body: JSON.stringify({
      title: f.title.trim() || (f.course ? `${f.course} exam` : "Exam"), courseCode: f.course || undefined,
      start: instant(f.date, f.start), end: instant(f.date, f.end),
    }) });
    return "Exam added to your calendar.";
  }
  return (
    <FormDialog title="Add exam" action="Save exam" onSave={save} onDone={onDone} onCancel={onCancel}>
      <CourseChips value={f.course} onChange={(course) => setF({ ...f, course })} />
      <label className={LABEL}>Name (optional)
        <input className={FIELD} value={f.title} maxLength={120} placeholder="e.g. Mid-sem" autoComplete="off" onChange={(e) => setF({ ...f, title: e.target.value })} />
      </label>
      <label className={LABEL}>Date
        <input type="date" required min={today()} className={FIELD} value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} />
      </label>
      <div className="grid grid-cols-2 gap-3">
        <label className={LABEL}>Starts
          <input type="time" required className={FIELD} value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} />
        </label>
        <label className={LABEL}>Ends
          <input type="time" required className={FIELD} value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} />
        </label>
      </div>
    </FormDialog>
  );
}

/** A workbook assignment with its due date and deliverables (the same API as the Workbook's form). */
export function AddAssignmentDialog({ onDone, onCancel }: Props) {
  const [f, setF] = useState({ course: "", title: "", date: "", time: "23:59", deliverables: "" });
  const [key] = useState(() => requestKey("asg"));
  async function save() {
    if (!f.title.trim()) throw new Error("Give the assignment a title.");
    await api("/api/assignments", { method: "POST", body: JSON.stringify({
      title: f.title.trim(), courseCode: f.course || undefined, dueAt: instant(f.date, f.time),
      deliverables: f.deliverables.split("\n").map((d) => d.trim()).filter(Boolean), requestKey: key,
    }) });
    return "Assignment added.";
  }
  return (
    <FormDialog title="Add assignment" action="Save assignment" onSave={save} onDone={onDone} onCancel={onCancel}>
      <CourseChips value={f.course} onChange={(course) => setF({ ...f, course })} />
      <label className={LABEL}>Title
        <input required className={FIELD} value={f.title} maxLength={200} autoComplete="off" onChange={(e) => setF({ ...f, title: e.target.value })} />
      </label>
      <div className="grid grid-cols-2 gap-3">
        <label className={LABEL}>Due date
          <input type="date" required min={today()} className={FIELD} value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} />
        </label>
        <label className={LABEL}>Due time
          <input type="time" required className={FIELD} value={f.time} onChange={(e) => setF({ ...f, time: e.target.value })} />
        </label>
      </div>
      <label className={LABEL}>Deliverables (optional, one per line)
        <textarea rows={3} className={`${FIELD} h-auto py-2`} value={f.deliverables} onChange={(e) => setF({ ...f, deliverables: e.target.value })} />
      </label>
    </FormDialog>
  );
}
