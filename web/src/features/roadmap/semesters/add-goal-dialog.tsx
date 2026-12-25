"use client";

import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { trap } from "@/components/ui/drawer";
import { toast } from "@/components/ui/toast";
import type { QuizzesData } from "@/features/workbook/types";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";

/** "Add short-term goal": exam prep, a course and the exam date (both required, every goal has a deadline). Other short
 *  goals are made by adding skills on Goals, or by asking Polaris. */
export function AddGoalDialog({ goal, onClose }: { goal?: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const courses = (useApi<QuizzesData>("/api/quizzes").data?.courses ?? []).filter((c) => c.code !== "SKILLS");
  const [course, setCourse] = useState("");
  const [date, setDate] = useState("");
  const [pending, setPending] = useState(false);
  const today = new Date().toLocaleDateString("en-CA");

  useEffect(() => {
    if (!dialog.current || dialog.current.open) return;
    dialog.current.showModal();
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!course || !date || pending) return;
    setPending(true);
    try {
      await api("/api/short-goals/exam-prep", { method: "POST", body: JSON.stringify({ courseCode: course, targetDate: date }) });
      toast.success("Exam prep added. Schedule your week to place its topics.");
      window.dispatchEvent(new CustomEvent("buddy:changed"));
      dialog.current?.close();
      onClose();
    } catch (err) {
      toast.error(err instanceof ApiError && err.detail ? err.detail : "The goal couldn’t be added.");
      setPending(false);
    }
  }
  const input = "h-12 w-full rounded-xl border border-line-strong bg-surface px-3 text-[15px] text-ink";

  return (
    <dialog ref={dialog} aria-labelledby="add-goal-title" onKeyDown={trap}
      onCancel={(e) => { e.preventDefault(); onClose(); }} onClick={(e) => { if (e.target === e.currentTarget && !course && !date) onClose(); }}
      className="m-auto h-[min(640px,calc(100dvh-32px))] w-[min(680px,calc(100vw-32px))] overflow-hidden rounded-3xl bg-surface p-0 text-left text-text shadow-[0_24px_64px_rgba(0,0,0,0.28)] backdrop:bg-ink/40">
      <form onSubmit={submit} className="flex h-full flex-col">
        <div className="flex shrink-0 items-center gap-2.5 border-b border-line px-6 py-4">
          <BuddyMark aria-hidden className="size-5 shrink-0" />
          <h2 id="add-goal-title" className="mr-auto text-xl font-extrabold text-ink">Add a short-term goal</h2>
          <button type="button" aria-label="Close" onClick={onClose} className="grid size-[34px] shrink-0 place-items-center rounded-full border border-line-strong text-ink hover:bg-fill">
            <X aria-hidden className="size-4" />
          </button>
        </div>
        <div className="flex min-h-0 flex-1 overflow-y-auto px-6 sm:px-10">
          <div className="m-auto flex w-full flex-col items-center gap-4 py-5 text-center">
            <h3 id="add-goal-question" className="text-[26px] leading-tight font-black tracking-[-0.01em] text-balance text-ink">Which exam are you preparing for?</h3>
            <p id="add-goal-help" className="-mt-2 text-[15px] leading-[1.45] text-muted">
              Its topics join your plan before the date{goal ? ` alongside your goal, ${goal}` : ""}, and leave it as you master them.
            </p>
            <label className="grid w-full gap-1 text-left text-xs font-bold text-muted">Course
              <select required className={input} value={course} onChange={(e) => setCourse(e.target.value)}>
                <option value="">Pick a course</option>
                {courses.map((c) => <option key={c.code} value={c.code}>{c.code} · {c.name}</option>)}
              </select>
            </label>
            <label className="grid w-full gap-1 text-left text-xs font-bold text-muted">Exam date
              <input type="date" required min={today} className={input} value={date} onChange={(e) => setDate(e.target.value)} />
            </label>
          </div>
        </div>
        <div className="flex shrink-0 justify-center border-t border-line px-6 py-5">
          <button type="submit" disabled={!course || !date || pending}
            className="h-[60px] w-full max-w-[520px] rounded-full bg-ink px-6 text-[17px] font-extrabold text-white shadow-[0_10px_28px_rgba(59,99,251,0.22)] disabled:bg-[#b9b9b9] sm:h-[72px] sm:text-[19px]">
            {pending ? "Adding…" : "Add exam prep"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
