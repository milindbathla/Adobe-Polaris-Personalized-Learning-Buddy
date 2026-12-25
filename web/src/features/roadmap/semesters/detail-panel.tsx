"use client";

import Link from "next/link";
import { WatchLecture } from "@/components/ui/watch-lecture";
import type { useTopicChecks } from "@/features/course/topic-checks";
import { useApi } from "@/hooks/use-api";
import { askBuddy } from "@/lib/buddy";
import { ROUTES } from "@/lib/constants";
import { NodeMenu } from "../plan/node-menu";
import type { PlanHistory } from "../plan/use-plan-history";
import type { PlanSemester } from "../types";
import { coursePercent, DARK, LABEL, meetingText, PILL, TAG, type Skill } from "./shared";
import type { Selection } from "./semester-card";

const noop = () => {};
const DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });

function Facts({ facts }: { facts: [string, string][] }) {
  return (
    <dl className="grid grid-cols-2 gap-2.5">
      {facts.map(([k, v]) => (
        <div key={k} className="rounded-xl border border-line px-3 py-2.5"><dt className="text-xs text-muted">{k}</dt><dd className="text-sm font-bold">{v}</dd></div>
      ))}
    </dl>
  );
}

/** One course, open course or skill, shown in the card over its row. `extra`: edit actions. */
export function DetailCard({ selection, semesters, skills, checks, history, extra }: {
  selection: Selection;
  semesters: PlanSemester[];
  skills: Skill[];
  checks: ReturnType<typeof useTopicChecks>;
  history: PlanHistory;
  extra?: React.ReactNode;
}) {
  const semester = selection.kind === "skill" ? semesters.find((s) => s.state === "now") : semesters.find((s) => s.number === selection.semester);
  const course = selection.kind === "course" ? semester?.courses.find((c) => c.id === selection.id) : undefined;
  const open = selection.kind === "open" ? semester?.open.find((o) => o.id === selection.id) : undefined;
  const skill = selection.kind === "skill" ? skills.find((k) => k.id === selection.id) : undefined;
  // This semester's cards carry their topics; the others are read when opened.
  const fetched = useApi<{ topics: string[] }>(course && !course.topics ? `/api/roadmap/course?code=${course.code}&term=${semester?.term}` : null);
  const topics = course?.topics ?? fetched.data?.topics;
  const title = course?.title ?? open?.title ?? skill?.title;
  if (!title || !semester) return null;

  const past = semester.state === "completed", now = semester.state === "now";
  const status = past ? "Completed" : !now ? "Planned" : semester.unregistered && course ? "Not yet registered" : "Ongoing";
  const ticked = course ? checks.done(course.code) : [];
  const percent = skill ? skill.percent : course ? (past ? 100 : coursePercent({ ...course, topics }, ticked)) : 0;

  return (
    <div className="flex flex-col gap-4">
      <div>
        <p className="flex items-center gap-2 text-xs text-muted"><span translate="no" className={TAG}>{course?.code ?? (skill ? "Skill" : "Open")}</span>Semester {semester.number} · {semester.when}</p>
        <h4 className="mt-1 text-base font-bold text-ink">{title}</h4>
      </div>
      {/* editing: the choices come first, so they are visible without scrolling the card */}
      {extra}
      <div className="flex flex-col gap-5">
        {!open && (
          <div className="flex flex-col gap-2 rounded-xl border border-line bg-fill p-3.5">
            <div className="flex items-baseline justify-between"><b className="text-sm">{skill ? "In progress" : status}</b><b className="text-xl">{percent}%</b></div>
            <span aria-hidden className="h-2 overflow-hidden rounded-full bg-teal-soft"><span className="block h-full rounded-full bg-teal" style={{ width: `${percent}%` }} /></span>
            {skill?.note && <span className="text-xs text-muted">{skill.note}</span>}
          </div>
        )}
        {course && (
          <>
            <Facts facts={[["Credits", String(course.credits)], [past ? "Grade" : "Class times", past ? course.grade ?? "Not recorded" : meetingText(course.meetings)],
              ["Slot", course.slot ?? "Not in your plan"], ["Status", status]]} />
            {(course.why || course.builds) && (
              <section className="flex flex-col gap-1">
                <h3 className={LABEL}>Why this course</h3>
                {course.why && <p className="text-sm">{course.why}</p>}
                {course.builds && <p className="text-sm text-muted">Builds {course.builds}</p>}
              </section>
            )}
            <section className="flex flex-col">
              <h3 className={`${LABEL} pb-1.5`}>Topics{topics ? ` · ${topics.length}` : ""}</h3>
              {!topics && <p className="text-[13px] text-muted">{fetched.error ?? "Loading topics…"}</p>}
              {topics?.length === 0 && <p className="text-[13px] text-muted">No syllabus topics on record.</p>}
              {topics?.map((t) => (
                <label key={t} className="flex items-center gap-3 border-t border-line py-2.5 text-sm font-semibold">
                  {now ? <input type="checkbox" checked={ticked.includes(t)} disabled={!checks.ready} onChange={() => checks.toggle(course.code, t)} className="size-4 accent-[var(--color-teal)]" /> : null}
                  <span className="mr-auto">{t}</span>
                  <span className="text-xs font-normal text-muted">{past ? "Done" : now ? (ticked.includes(t) ? "Done" : "Not done") : "Planned"}</span>
                </label>
              ))}
            </section>
          </>
        )}
        {open && (
          <>
            <Facts facts={[["Credits", String(open.credits)], ["Status", status]]} />
            <section className="flex flex-col gap-1"><h3 className={LABEL}>Why this</h3><p className="text-sm">{open.why}</p></section>
          </>
        )}
        {skill && (
          <section className="flex flex-col">
            <h3 className={`${LABEL} pb-1.5`}>Study items · {skill.items.length}</h3>
            {skill.items.map((i) => (
              <div key={i.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line py-2.5">
                <span className="min-w-[12rem] flex-1">
                  <b className="block text-sm">{i.title}</b>
                  <span className="text-xs text-muted">{i.kind} · {DAY.format(new Date(i.start))} · {Math.round((Date.parse(i.end) - Date.parse(i.start)) / 60_000)} min{i.progress === 100 ? " · Done" : ""}</span>
                </span>
                {i.watchUrl && <WatchLecture href={i.watchUrl} title={i.title} />}
                {i.refId && <NodeMenu item={i} history={history} onOpenChange={noop} />}
              </div>
            ))}
          </section>
        )}
      </div>
      <div className="flex gap-2">
        {course && <Link href={ROUTES.course(course.code)} className={`${PILL} flex-1 justify-center`}>Open course</Link>}
        <button type="button" className={`${DARK} flex-1`} onClick={() => askBuddy({ text: `Tell me about “${title}” in my plan.`, screen: "PLAN", selectedRef: course?.code })}>Ask Polaris about this</button>
      </div>
    </div>
  );
}
