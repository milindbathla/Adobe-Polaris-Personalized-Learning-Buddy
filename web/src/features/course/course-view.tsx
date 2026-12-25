"use client";

import { ArrowRight, Check, FileText } from "lucide-react";
import Link from "next/link";
import { buttonClass } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { CountUp } from "@/components/ui/count-up";
import { ProgressBar } from "@/components/ui/progress";
import { EmptyState } from "@/components/ui/states";
import { Loaded } from "@/features/dashboard/loaded";
import { dueLine, statusLabel } from "@/features/workbook/assignments/status";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import { useTopicChecks } from "./topic-checks";
import type { CourseDetail } from "./types";

const TOPIC_LABEL = { done: "Done", inProgress: "In progress" };
const ROW = "flex w-full items-center gap-3 border-b border-fill py-[11px] text-left";

function Section({ id, title, className, children }: { id: string; title: string; className?: string; children: React.ReactNode }) {
  return (
    <Card aria-labelledby={id} className={cn("flex min-w-0 flex-col gap-2 border-hover!", className)}>
      <h2 id={id} className="text-lg font-extrabold">{title}</h2>
      {children}
    </Card>
  );
}

function Text({ title, meta }: { title: string; meta: string }) {
  return (
    <span className="mr-auto flex min-w-0 flex-col gap-px">
      <b className="text-sm wrap-anywhere">{title}</b>
      <span className="text-xs text-muted">{meta}</span>
    </span>
  );
}

export function CourseView({ code }: { code: string }) {
  const state = useApi<CourseDetail>(`/api/course/${code}`);
  const checks = useTopicChecks();

  return (
    <div className="rise grid grid-cols-1 gap-5">
      <Loaded state={state} label="Loading course">
        {(course) => (
          <>
            <header className="flex flex-col gap-2">
              <p className="text-[13px] text-muted">{course.code}{course.semester > 0 && ` · Semester ${course.semester}`}</p>
              <h1 className="text-4xl font-bold text-balance text-ink">{course.name}</h1>
              <p className="text-sm text-sub">{course.state}</p>
              {course.topics.length > 0 && checks.ready && (() => {
                const mine = course.topics.filter((t) => checks.done(code).includes(t.name)).length;
                const pct = Math.round((mine / course.topics.length) * 100);
                return (
                  <div className="flex max-w-md items-center gap-3">
                    <ProgressBar value={pct} label={`Topics you have finished in ${course.name}`} className="flex-1" />
                    <span className="text-sm font-bold tabular-nums">{mine} of {course.topics.length} topics · {pct}%</span>
                  </div>
                );
              })()}
              {course.progress ? (
                <div className="flex max-w-md items-center gap-3">
                  <ProgressBar value={course.progress} label={`${course.name} progress`} className="flex-1" />
                  <span className="text-sm font-bold tabular-nums"><CountUp value={course.progress} suffix="%" /></span>
                </div>
              ) : (
                !checks.started(code) && <p className="text-sm text-muted">Tick the topics you have finished to track your progress.</p>
              )}
            </header>

            <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-2">
              <Section id="topics-heading" title="Topics">
                {!course.topics.length && <EmptyState title="No syllabus in the knowledge base" hint="This course has no syllabus record yet." />}
                <ol>
                  {course.topics.map((t, i) => {
                    const ticked = checks.done(code).includes(t.name);
                    return (
                      <li key={t.name} className={cn(ROW, "py-0!")}>
                        <button type="button" role="checkbox" aria-checked={ticked} onClick={() => checks.toggle(code, t.name)}
                          className="flex min-w-0 flex-1 items-center gap-3 py-[11px] text-left">
                          <span aria-hidden className={cn("grid size-6 shrink-0 place-items-center rounded-full text-xs font-bold tabular-nums transition-colors", ticked ? "bg-teal text-white" : "bg-fill")}>
                            {ticked || t.status === "done" ? <Check className="size-3.5" /> : i + 1}
                          </span>
                          <b className={cn("mr-auto min-w-0 text-sm", ticked && "text-muted line-through")}>{t.name}</b>
                          {t.status !== "notStarted" && <Chip tone={t.status === "inProgress" ? "solid" : "soft"}>{TOPIC_LABEL[t.status]}</Chip>}
                        </button>
                      </li>
                    );
                  })}
                </ol>
              </Section>

              <div className="grid min-w-0 grid-cols-1 gap-5">
                <Section id="quizzes-heading" title="Quizzes">
                  {course.quizzes.length ? (
                    <ul>
                      {course.quizzes.map((q) => (
                        <li key={q.id}>
                          {q.status === "todo" ? (
                            <div className={ROW}>
                              <Text title={`${q.number}: ${q.topic}`} meta={`${q.questionCount} questions · ${q.minutes} min · ${q.availability}`} />
                              <Link href={ROUTES.quiz(q.id)} aria-label={`Start quiz ${q.number}`} className={buttonClass({ size: "sm" })}>Start quiz</Link>
                            </div>
                          ) : (
                            <Link href={`${ROUTES.workbook}?tab=quizzes&open=${q.id}`} className={cn(ROW, "hover:bg-page")}>
                              <Text title={`${q.number}: ${q.topic}`} meta={`Taken ${q.takenAt} · scored ${q.score} of 10`} />
                              <ArrowRight aria-hidden className="nudge-x size-3.5 shrink-0" />
                            </Link>
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <EmptyState title="No quizzes to show" hint={course.state} />
                  )}
                </Section>

                <Section id="assignments-heading" title="Assignments">
                  {course.assignments.length ? (
                    <ul>
                      {course.assignments.map((a) => (
                        <li key={a.id}>
                          <Link href={`${ROUTES.workbook}?tab=assignments&open=${a.id}`} className={cn(ROW, "hover:bg-page")}>
                            <Text title={`${a.shortName}: ${a.title}`} meta={dueLine(a)} />
                            <Chip>{statusLabel(a)}</Chip>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <EmptyState title="No assignments to show" />
                  )}
                </Section>

                <Section id="resources-heading" title="Resources">
                  <ul>
                    {course.resources.map((r) => (
                      <li key={r.title}>
                        <a href="#topics-heading" className={cn(ROW, "hover:bg-page")}>
                          <FileText aria-hidden className="size-4 shrink-0 text-sub" />
                          <Text title={r.title} meta={r.meta} />
                        </a>
                      </li>
                    ))}
                  </ul>
                </Section>
              </div>
            </div>
          </>
        )}
      </Loaded>
    </div>
  );
}
