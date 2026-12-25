"use client";

import Link from "next/link";
import { useState } from "react";
import { band } from "@/components/ui/progress";
import { Segmented } from "@/components/ui/segmented";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import type { useApi } from "@/hooks/use-api";
import type { ExamDetail } from "@/features/workbook/types";
import { DEMO_NOW, ROUTES } from "@/lib/constants";
import { courseColourOf } from "@/lib/palette";
import { cn } from "@/lib/cn";
import { Panel } from "./panel";
import type { ProgressData } from "./types";

const VIEWS = [
  { value: "course", label: "Courses" },
  { value: "exam", label: "Exams" },
] as const;

export const daysUntil = (at: string) => Math.max(0, Math.ceil((new Date(at).getTime() - DEMO_NOW.getTime()) / 86_400_000));
export const inDays = (n: number) => (n === 0 ? "today" : `in ${n} day${n === 1 ? "" : "s"}`);

function Table({ head, children }: { head: string[]; children: React.ReactNode }) {
  return (
    <div role="region" aria-labelledby="academic-heading" tabIndex={0} className="overflow-x-auto">
      <table className="w-full min-w-[680px] text-left text-[13px]">
        <thead>
          <tr className="border-b border-[#ededed] text-xs text-muted [&>th]:pr-4 [&>th]:pb-2 [&>th]:font-normal">
            {head.map((h) => <th key={h} scope="col">{h}</th>)}
          </tr>
        </thead>
        <tbody className="[&>tr]:border-b [&>tr]:border-fill [&>tr>*]:py-3 [&>tr>*]:pr-4">{children}</tbody>
      </table>
    </div>
  );
}

const tag = "inline-block rounded-md border border-line bg-fill px-2 py-[3px] text-xs font-bold whitespace-nowrap text-sub";
const status = "inline-block rounded-full px-2.5 py-1 text-xs font-bold whitespace-nowrap";
const NEUTRAL = "bg-fill text-sub";
const GOOD = "bg-teal-soft text-teal-ink";

/** Ten segments in the course's colour. */
function Segments({ value, color, label }: { value: number; color: string; label: string }) {
  return (
    <div role="progressbar" aria-label={label} aria-valuenow={value} aria-valuemin={0} aria-valuemax={100} className="flex min-w-0 flex-1 gap-1">
      {Array.from({ length: 10 }, (_, i) => (
        <span key={i} className="h-2.5 min-w-0 flex-1 rounded-full" style={{ background: i < Math.round(value / 10) ? color : `${color}26` }} />
      ))}
    </div>
  );
}

export function AcademicCard({ courses, exams }: { courses: ProgressData["courses"]; exams: ReturnType<typeof useApi<ExamDetail[]>> }) {
  const [view, setView] = useState<(typeof VIEWS)[number]["value"]>("course");
  const codes = courses.map((c) => c.code);
  const colour = (code: string) => courseColourOf(code, codes).hex;
  const next = exams.data?.[0];
  const aside = view === "course" ? `${courses.length} course${courses.length === 1 ? "" : "s"} this semester`
    : next ? `next exam ${inDays(daysUntil(next.at))}` : "from your calendar";

  return (
    <Panel id="academic-heading" title="Academics" aside={aside} href={ROUTES.dashboard}
      actions={<Segmented label="Academics view" options={VIEWS} value={view} onChange={setView} />}>
      {view === "course" ? (
        courses.length ? (
          <Table head={["Course", "", "Topics practised", "What it means", "Status"]}>
            {courses.map((c) => {
              const pct = c.total ? Math.round((c.done / c.total) * 100) : 0;
              return (
                <tr key={c.code}>
                  <td><span className={tag}>{c.code}</span></td>
                  <th scope="row">
                    <Link href={ROUTES.course(c.code)} className="font-bold text-ink hover:underline">{c.name}</Link>
                    <span className="block text-xs font-normal text-muted">{c.total} topics in the syllabus</span>
                  </th>
                  <td className="w-[32%]">
                    <span className="flex items-center gap-3">
                      <Segments value={pct} color={colour(c.code)} label={`${c.code} topics practised`} />
                      <b className="w-9 text-right text-ink tabular-nums">{pct}%</b>
                    </span>
                  </td>
                  <td className="text-sub">{c.grade === "—" ? "No quiz answers yet" : c.grade}</td>
                  <td><span className={cn(status, c.done ? GOOD : NEUTRAL)}>{c.done ? `${c.done} of ${c.total}` : "Not started"}</span></td>
                </tr>
              );
            })}
          </Table>
        ) : <p className="text-sm text-muted">No courses in your plan yet.</p>
      ) : !exams.data ? (
        exams.error ? <ErrorState message={exams.error} onRetry={exams.retry} />
          : exams.unavailableMessage ? <EmptyState title="Not available yet" hint={exams.unavailableMessage} />
          : <LoadingState label="Loading exams" />
      ) : exams.data.length ? (
        <Table head={["Course", "", "Preparation estimate", "What it means", "Status"]}>
          {exams.data.map((e) => (
            <tr key={e.id}>
              <td><span className={tag}>{e.courseCode === "TERM" ? "Term" : e.courseCode}</span></td>
              <th scope="row">
                <span className="font-bold text-ink">{e.name}</span>
                <span className="block text-xs font-normal text-muted">{e.courseName} · {e.duration}</span>
              </th>
              <td className="w-[32%]">
                <span className="flex items-center gap-3">
                  <Segments value={e.readiness} color={colour(e.courseCode)} label={`${e.name} preparation estimate`} />
                  <b className="w-9 text-right text-ink tabular-nums">{e.readiness}%</b>
                </span>
              </td>
              <td className="text-sub">{inDays(daysUntil(e.at))}{e.marks ? ` · ${e.marks} marks` : ""}</td>
              <td><span className={cn(status, e.readiness >= 70 ? GOOD : e.readiness >= 40 ? NEUTRAL : "bg-[#fcf1e1] text-[#946012]")}>{band(e.readiness).word}</span></td>
            </tr>
          ))}
        </Table>
      ) : <p className="text-sm text-muted">No upcoming exams on your calendar.</p>}
    </Panel>
  );
}
