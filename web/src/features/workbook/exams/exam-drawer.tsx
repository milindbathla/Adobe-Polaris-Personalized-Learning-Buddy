import { BuddyMark } from "@/components/ui/buddy-mark";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, buttonClass } from "@/components/ui/button";
import { CountUp } from "@/components/ui/count-up";
import { Drawer } from "@/components/ui/drawer";
import { Ring } from "@/components/ui/progress";
import { toast } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { askBuddy } from "@/lib/buddy";
import { ASSISTANT_NAME, ROUTES } from "@/lib/constants";
import { dayDate, daysFromNow, planWhen, WEEKDAYS } from "../shared/format";
import { CodeChip, SectionTitle } from "../shared/ui";
import type { ExamDetail } from "../types";
import { TopicTable } from "./topic-table";
import { isWeak } from "./topics";

export function ExamDrawer({ exam, onClose, onChanged }: { exam: ExamDetail; onClose: () => void; onChanged: () => void }) {
  const router = useRouter();
  const [making, setMaking] = useState(false);
  const [editing, setEditing] = useState(false);
  const course = exam.courseCode !== "TERM" ? exam.courseCode : undefined;

  /** A mock test: a mixed quiz on the exam's course, due on the exam day, saved to the Quizzes tab. */
  async function mockTest() {
    if (!course) return;
    setMaking(true);
    try {
      const r = await api<{ quizId: string }>("/api/quizzes", { method: "POST", body: JSON.stringify({
        courseCode: course, format: "mixed", title: `Mock test · ${exam.name}`, dueAt: exam.at }) });
      router.push(ROUTES.quiz(r.quizId));
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The mock test couldn’t be made.");
      setMaking(false);
    }
  }

  // only exams the student added themselves can be edited or removed (their calendar ids start with evt_stu_)
  const eventId = exam.id.split("@")[0];
  async function remove() {
    if (!window.confirm("Remove this exam from your calendar?")) return;
    try {
      await api(`/api/timeline/events/${encodeURIComponent(eventId)}`, { method: "PATCH", body: JSON.stringify({ action: "delete" }) });
      toast.success("Exam removed.");
      onChanged();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The exam couldn’t be removed.");
    }
  }

  const plan = [
    ...exam.plan.map((p) => ({ when: planWhen(p.at, ", "), what: `${p.title}, ${p.detail}` })),
    { when: `${WEEKDAYS[new Date(exam.at).getDay()]}, morning`, what: "Quick recap of weak topics" },
  ];

  return (
    <Drawer
      title={`${exam.courseName}, ${exam.name}`}
      eyebrow={<CodeChip code={course ?? "All courses"}>{dayDate(exam.at)}</CodeChip>}
      onClose={onClose}
      footer={
        <>
          <span className="mr-auto text-[13px] text-muted">Prep for the whole exam</span>
          {eventId.startsWith("evt_stu_") && <Button variant="secondary" onClick={() => setEditing(!editing)}>{editing ? "Cancel edit" : "Edit exam"}</Button>}
          {eventId.startsWith("evt_stu_") && <Button variant="negative" onClick={() => void remove()}>Remove exam</Button>}
          {exam.quizId && <Link href={ROUTES.quiz(exam.quizId)} className={buttonClass({ variant: "accent" })}>Exam quiz</Link>}
          {course && <Button variant="secondary" disabled={making} onClick={() => void mockTest()}>{making ? "Making…" : "Mock test"}</Button>}
          <Link href={`${ROUTES.workbook}?tab=flashcards`} className={buttonClass({ variant: "secondary" })}>Flash cards</Link>
          <Button variant="secondary" onClick={() => askBuddy({ text: `Help me prepare for ${exam.name}.`, screen: "CALENDAR", selectedRef: exam.courseCode })}><BuddyMark className="size-4" />Ask {ASSISTANT_NAME}</Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
        {editing && <EditExam exam={exam} eventId={eventId} onSaved={onChanged} />}
        <section className="flex items-center gap-[18px] rounded-[14px] bg-page px-[18px] py-4">
          <Ring value={exam.readiness} size={66} stroke={7}>
            <span className="text-[15px]"><CountUp value={exam.readiness} suffix="%" /></span>
          </Ring>
          <span className="mr-auto grid gap-0.5">
            <b className="text-base">{exam.topics.filter(isWeak).length} weak of {exam.topics.length} topics</b>
            <span className="text-[13px] text-sub">{exam.topics.length ? "Practise those first and readiness should pass 80%." : "No topics are linked to this exam yet."}</span>
          </span>
          <span className="grid justify-items-end">
            <b className="text-3xl leading-none">{daysFromNow(exam.at)}</b>
            <span className="text-xs text-muted">days left</span>
          </span>
        </section>
        <TopicTable topics={exam.topics} quizId={exam.quizId} />
        <section className="grid gap-3">
          <SectionTitle>{ASSISTANT_NAME.toUpperCase()}&apos;S PLAN</SectionTitle>
          {plan.map((p, i) => (
            <div key={i} className="flex items-start gap-3">
              <span className={cn("mt-[5px] size-2.5 shrink-0 rounded-full", i === 0 ? "bg-text" : "border-2 border-faint")} />
              <span className="grid min-w-0 wrap-anywhere">
                <b className="text-sm">{p.when}</b>
                <span className="text-[13px] text-sub">{p.what}</span>
              </span>
            </div>
          ))}
        </section>
        <section className="grid gap-2">
          <SectionTitle>PAST EVALUATIONS</SectionTitle>
          {!exam.past.length && <p className="text-sm text-muted">No past evaluations on these topics yet.</p>}
          {exam.past.length > 0 && <div className="flex h-[120px] items-end gap-2.5">
            {exam.past.map((p, i) => (
              <div key={i} className="flex h-full flex-1 flex-col items-center justify-end gap-1">
                <span className="text-xs font-bold">{p.score.toFixed(1)}</span>
                <span className="w-full rounded-t bg-text" style={{ height: p.score * 8 }} />
                <span className="text-[12px] text-muted">{p.label}</span>
              </div>
            ))}
          </div>}
        </section>
      </div>
    </Drawer>
  );
}

/** Name, date and times of an exam the student added (the calendar's rename and move). */
function EditExam({ exam, eventId, onSaved }: { exam: ExamDetail; eventId: string; onSaved: () => void }) {
  const day = (iso: string) => new Date(iso).toLocaleDateString("en-CA"); // YYYY-MM-DD, local
  const time = (iso: string) => new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const was = { title: exam.name, date: day(exam.at), from: time(exam.at), to: time(exam.until) };
  const [f, setF] = useState(was);
  const [pending, setPending] = useState(false);
  const moved = f.date !== was.date || f.from !== was.from || f.to !== was.to;
  const problem = moved && f.date && f.date < day(new Date().toISOString()) ? "The date has passed." : f.from && f.to && f.to <= f.from ? "“To” must be later than “From”." : "";
  const input = "h-10 rounded-xl border border-line bg-surface px-3 text-sm";

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setPending(true);
    const patch = (body: object) => api(`/api/timeline/events/${encodeURIComponent(eventId)}`, { method: "PATCH", body: JSON.stringify(body) });
    try {
      if (f.title.trim() !== was.title) await patch({ action: "rename", title: f.title.trim() });
      if (moved) await patch({ action: "move", start: new Date(`${f.date}T${f.from}`).toISOString(), end: new Date(`${f.date}T${f.to}`).toISOString() });
      toast.success("Exam updated.");
      onSaved();
    } catch (err) {
      toast.error(err instanceof ApiError && err.detail ? err.detail : "The exam couldn’t be updated.");
      setPending(false);
    }
  }

  return (
    <form onSubmit={save} className="grid gap-3 rounded-xl bg-fill p-3.5">
      <label className="grid gap-1 text-xs font-bold text-muted">Name
        <input required maxLength={120} className={input} value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></label>
      <div className="grid grid-cols-3 gap-2">
        <label className="grid gap-1 text-xs font-bold text-muted">Date<input required type="date" className={input} value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></label>
        <label className="grid gap-1 text-xs font-bold text-muted">From<input required type="time" className={input} value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></label>
        <label className="grid gap-1 text-xs font-bold text-muted">To<input required type="time" className={input} value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></label>
      </div>
      {problem && <p role="alert" className="text-xs text-red">{problem}</p>}
      <Button type="submit" size="sm" className="justify-self-end" disabled={pending || !f.title.trim() || !!problem}>{pending ? "Saving…" : "Save changes"}</Button>
    </form>
  );
}
