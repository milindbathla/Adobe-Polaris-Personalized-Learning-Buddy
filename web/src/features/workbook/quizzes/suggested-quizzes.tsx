"use client";

import { CalendarPlus } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import type { QuizSuggestion } from "@/server/backend/practice";
import { Panel } from "../shared/ui";

/** "2026-12-03T18:00" in the browser's zone -> an ISO time with its offset (the calendar refuses naive times). */
function withZone(local: string) {
  const d = new Date(local);
  const off = -d.getTimezoneOffset();
  const pad = (n: number) => String(Math.floor(Math.abs(n))).padStart(2, "0");
  return `${local}:00${off >= 0 ? "+" : "-"}${pad(off / 60)}:${pad(off % 60)}`;
}

function tomorrowEvening() {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  d.setHours(18, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T18:00`;
}

/** D79: quizzes the planner suggests. They are not in the weekly plan: the student picks a time, the quiz goes on the
 *  Quizzes tab (from Buddy) and a fixed test goes on the calendar, which the next plan works around. */
export function SuggestedQuizzes({ onAccepted }: { onAccepted: () => void }) {
  const { data, retry } = useApi<{ suggestions: QuizSuggestion[] }>("/api/quizzes/suggestions");
  const [picked, setPicked] = useState<string | null>(null);
  const [when, setWhen] = useState(tomorrowEvening);
  const [pending, setPending] = useState(false);
  if (!data?.suggestions.length) return null;

  async function accept(s: QuizSuggestion) {
    setPending(true);
    try {
      await api("/api/quizzes/suggestions", { method: "POST", body: JSON.stringify({
        courseCode: s.course_code, skillId: s.skill_id, topic: s.topic ?? undefined, title: s.title,
        start: withZone(when), minutes: 30, requestKey: requestKey("qs") }) });
      toast.success("Quiz scheduled. It’s on your calendar, and your plan will work around it.");
      setPicked(null);
      retry();
      onAccepted();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The quiz couldn’t be scheduled.");
    }
    setPending(false);
  }

  return (
    <Panel title="Suggested by Polaris" aside="Counts towards your skill levels">
      <ul className="divide-y divide-line">
        {data.suggestions.map((s) => {
          const key = `${s.course_code}:${s.skill_id}`;
          return (
            <li key={key} className="grid gap-2 px-3 py-3">
              <div className="flex flex-wrap items-start gap-3">
                <BuddyMark aria-hidden className="mt-0.5 size-4 shrink-0 text-sub" />
                <span className="grid min-w-0 flex-1 gap-0.5">
                  <b className="text-sm text-ink">{s.title}</b>
                  <span className="text-xs text-muted">{s.topic ? `${s.topic} · ` : ""}{s.reason} · take it by {new Date(s.suggest_by).toLocaleDateString()}</span>
                </span>
                {picked !== key && <Button size="sm" variant="secondary" onClick={() => setPicked(key)}><CalendarPlus aria-hidden className="size-4" />Schedule</Button>}
              </div>
              {picked === key && (
                <div className="flex flex-wrap items-center gap-2 pl-7">
                  <label className="text-xs text-muted" htmlFor={`qs-${key}`}>When</label>
                  <input id={`qs-${key}`} type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)}
                    className="h-9 rounded-xl border border-line bg-surface px-2 text-sm" />
                  <Button size="sm" disabled={pending || !when} onClick={() => void accept(s)}>{pending ? "Scheduling…" : "Add to my calendar"}</Button>
                  <Button size="sm" variant="secondary" onClick={() => setPicked(null)}>Cancel</Button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
