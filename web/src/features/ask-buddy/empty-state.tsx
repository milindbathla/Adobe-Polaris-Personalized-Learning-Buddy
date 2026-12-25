import { ArrowRight, ClipboardList, FileCheck, Target } from "lucide-react";
import { useApi } from "@/hooks/use-api";
import { daysUntil, inDays } from "@/features/progress/academic-card";
import type { ExamDetail } from "@/features/workbook/types";
import type { AssignmentRow } from "@/features/dashboard/types";
import type { ProgressData } from "@/features/progress/types";
import { cn } from "@/lib/cn";
import { TONES } from "@/lib/palette";

export const BUDDY_ORB = "bg-[linear-gradient(135deg,#f2a6bb_0%,#f4d2b2_55%,#f0b077_100%)]";

/** What a tapped suggestion sends: `ask` as written, `mode` the box mode it switches on (or none). */
export interface Pick { ask: string; mode: string | null }
interface Next { kind: keyof typeof LOOK; title: string; sub: string; pick: Pick }

/** The icon and colour of each kind of suggestion. */
const LOOK = {
  deadline: { Icon: ClipboardList, tone: TONES.violet },
  exam: { Icon: FileCheck, tone: TONES.orange },
  practice: { Icon: Target, tone: TONES.teal },
};

/** Up to three next steps from this student's own deadlines, next exam and biggest skill gaps. */
function nextSteps(deadlines: AssignmentRow[] | null, exams: ExamDetail[] | null, progress: ProgressData | null): Next[] {
  const out: Next[] = [];
  const due = deadlines?.[0];
  if (due) out.push({ kind: "deadline", title: `Find time for ${due.title}`, sub: due.meta, pick: { ask: `Help me find time to prepare for ${due.title}`, mode: null } });
  const exam = [...(exams ?? [])].sort((a, b) => a.at.localeCompare(b.at))[0];
  // a test on the calendar can also be the first deadline: say it once
  if (exam && !due?.title.includes(exam.name)) {
    out.push({ kind: "exam", title: `Prepare for ${exam.name}`, sub: `Exam ${inDays(daysUntil(exam.at))} · ${exam.readiness}% ready`, pick: { ask: `Help me prepare for ${exam.name}`, mode: null } });
  }
  for (const f of progress?.focus ?? []) {
    if (out.length === 3) break;
    out.push({ kind: "practice", title: `Practise ${f.title}`, sub: `${f.code ? `${f.code} · ` : ""}A gap on the way to your ${f.forGoal ? "goal" : "degree"}`, pick: { ask: `Quiz me on ${f.title}`, mode: "Quiz me" } });
  }
  return out;
}

/** The greeting and, when the student has something coming up, a short list of places to pick up from. */
export function EmptyState({ name, onPick }: { name?: string; onPick: (p: Pick) => void }) {
  const { data: deadlines } = useApi<AssignmentRow[]>("/api/dashboard/assignments");
  const { data: progress } = useApi<ProgressData>("/api/progress");
  const { data: exams } = useApi<ExamDetail[]>("/api/workbook/exams");
  const steps = nextSteps(deadlines, exams, progress);
  return (
    <div className="flex flex-col gap-6 pt-4 pb-2 sm:pt-14">
      <div className="flex flex-col gap-2">
        <h2 className="text-[28px] leading-[1.1] sm:text-[36px] font-extrabold tracking-[-0.02em] text-balance text-ink">
          {name ? `What are you working on, ${name}?` : "What are you working on?"}
        </h2>
        <p className="text-base text-sub">Ask about your courses, plan your week or practise a topic.</p>
      </div>
      {steps.length > 0 ? (
        <div className="flex flex-col gap-1">
          <h3 className="text-sm font-bold text-muted">Or pick up from here</h3>
          <ul className="flex flex-col">
            {steps.map((s) => {
              const { Icon, tone } = LOOK[s.kind];
              return (
                <li key={s.title} className="border-b border-line last:border-b-0">
                  <button type="button" onClick={() => onPick(s.pick)} className="group flex w-full items-center gap-3 rounded-lg py-3 text-left hover:bg-fill/60">
                    <span aria-hidden className={cn("grid size-10 shrink-0 place-items-center rounded-xl", tone.soft, tone.ink)}><Icon className="size-5" /></span>
                    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                      <b className="text-base font-bold text-ink">{s.title}</b>
                      <span className="text-sm text-sub">{s.sub}</span>
                    </span>
                    <ArrowRight aria-hidden className="nudge-x size-4 shrink-0 text-muted" />
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : (
        <p className="text-base text-sub">Tell me what you have this week and I will plan around it.</p>
      )}
    </div>
  );
}
