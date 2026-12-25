"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Chip } from "@/components/ui/chip";
import { CountUp } from "@/components/ui/count-up";
import { Blocks } from "@/components/ui/progress";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import type { Semester, SemesterCourse } from "./types";

function describe(course: SemesterCourse, semester: Semester) {
  const { topicsTotal: total, topicsDone: done } = course;
  const topics = `${done} of ${total} topics`;
  if (semester.status === "completed") {
    return { next: "Completed", pct: 100, value: course.grade, count: topics, tag: "Done" };
  }
  if (semester.status === "planned") {
    return { next: `Starts ${semester.from}`, pct: 0, value: "", count: `${total} topics`, tag: "Planned" };
  }
  const next = course.nextUp ? `Next: ${course.nextUp}` : "No syllabus topics yet";
  // The backend records no topic completion yet, so nothing done means unknown, not behind.
  if (!done) return { next, pct: 0, value: "—", count: `${total} topics`, tag: "Not tracked" };
  const pct = total ? Math.round((done / total) * 100) : 0;
  const tag = pct >= 80 ? "Ahead" : pct < 60 ? "Needs time" : "On track";
  return { next, pct, value: `${pct}%`, count: topics, tag };
}

const TAGS: Record<string, string> = {
  Ahead: "bg-teal-soft! text-teal-ink!",
  "Needs time": "border border-faint bg-surface! text-text!",
  Done: "bg-teal-soft! text-teal-ink!",
  Planned: "border border-line-strong bg-surface!",
  "Not tracked": "border border-line-strong bg-surface!",
};

export function CourseTable({ semester }: { semester: Semester }) {
  const router = useRouter();
  return (
    <table className="w-full table-fixed self-start text-left">
      <caption className="sr-only">Courses in semester {semester.n}</caption>
      <thead>
        <tr className="border-b border-[#EDEDED] text-xs text-muted [&>th]:pb-2 [&>th]:font-normal">
          <th scope="col" className="w-[92px]">Course</th>
          <th scope="col" className="w-[34%]"><span className="sr-only">Name</span></th>
          <th scope="col">Topics mastered</th>
          <th scope="col" className="w-[104px] text-right">Status</th>
        </tr>
      </thead>
      <tbody>
        {semester.courses.map((course) => {
          const row = describe(course, semester);
          const pct = /^(\d+)%$/.exec(row.value ?? "")?.[1];
          return (
            // The whole row opens the course. Not a link stretched over the row with ::after: a table row is not a
            // positioned box in every browser (Safari), so the stretched link covered the whole card instead and
            // every click there opened the last course. The name stays a real link for keyboard and screen readers.
            <tr key={course.code} onClick={(e) => { if (!(e.target as HTMLElement).closest("a")) router.push(ROUTES.course(course.code)); }}
              className="cursor-pointer border-b border-fill hover:bg-page [&>td]:py-3">
              <td>
                <span className="rounded-md bg-fill px-2 py-[3px] text-[12px] font-extrabold tracking-[0.03em] text-sub">{course.code}</span>
              </td>
              <td className="pr-4">
                <Link href={ROUTES.course(course.code)} className="block truncate text-sm font-bold hover:underline" title={course.name}>{course.name}</Link>
                <span className="block truncate text-xs text-muted">{row.next}</span>
              </td>
              <td className="pr-4">
                <span className="flex items-center gap-2.5">
                  <Blocks value={row.pct} label={`${course.code} topics mastered`} count={Math.min(course.topicsTotal, 10) || 10} className="min-w-0 flex-1" />
                  <b className="w-9 shrink-0 text-right text-[13px] tabular-nums">{semester.status === "planned" ? "" : pct
                    ? <><span aria-hidden><CountUp value={Number(pct)} suffix="%" /></span><span className="sr-only">{row.value}</span></>
                    : row.value}</b>
                  <span className="w-[72px] shrink-0 text-xs whitespace-nowrap text-muted tabular-nums">{row.count}</span>
                </span>
              </td>
              <td className="text-right">
                <Chip className={cn("text-[12px]!", TAGS[row.tag])}>{row.tag}</Chip>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
