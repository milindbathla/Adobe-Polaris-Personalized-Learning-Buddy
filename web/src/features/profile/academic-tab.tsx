"use client";

import { Check, Upload } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ComingSoonButton } from "@/components/ui/coming-soon";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import type { User } from "@/types/core";
import { readStore } from "../onboarding/welcome/storage";
import { saveSection, type ProfileData } from "./saved";
import { EYEBROW, TabHeading, TextField } from "./ui";

type Status = "done" | "current" | "next";
interface Stage { id: string; title: string; period: string; glyph: string; status: Status; fields: [key: string, label: string, placeholder: string][] }

const SEMESTER: Stage["fields"] = [["spi", "SPI or SGPA", "e.g. 8.6"], ["credits", "Credits earned", "e.g. 22"], ["courses", "Courses taken", "e.g. 5"], ["backlogs", "Backlogs", "e.g. None"]];

/** The programme, then eight semesters; the current semester comes from the signed-in student. */
function stagesOf(user: User): Stage[] {
  const stages: Stage[] = [
    { id: "ug", title: user.programme, period: "Your programme", glyph: "◆", status: "done", fields: [["university", "University", "e.g. your university"], ["course", "Course enrolled in", ""], ["batch", "Batch", "e.g. 2024–2028"], ["semester", "Current semester", ""], ["studentId", "Student ID or roll number", ""], ["cpi", "CPI or CGPA so far", user.semester === 1 ? "None yet in the first semester" : "Optional"]] },
  ];
  for (let n = 1; n <= 8; n++) {
    stages.push({ id: `sem${n}`, title: `Semester ${n}`, period: n < user.semester ? "Completed" : n === user.semester ? "Now" : "Upcoming", glyph: String(n),
      status: n < user.semester ? "done" : n === user.semester ? "current" : "next", fields: SEMESTER });
  }
  return stages;
}

type Vals = Record<string, string>;

/**
 * What is already known for each stage: the CPI on the student's record, and the details typed during onboarding
 * (university, batch, past semesters), which the onboarding screen keeps in this browser tab.
 */
function recordOf(user: User, journey?: Journey): Record<string, Vals> {
  const acad = { ...journey?.cards?.cur?.v, ...readStore<Vals | null>("acad", null) };
  const cpi = user.cpi != null ? String(user.cpi) : user.semester > 1 ? acad.cgpa || "" : "";
  const out: Record<string, Vals> = {
    ug: { university: acad.university || user.university, course: user.programme, batch: acad.batch || "", semester: String(user.semester), studentId: user.studentId, cpi },
  };
  for (let n = 1; n < user.semester; n++) {
    const sem = readStore<Vals | null>(`acadSem${n}`, null) ?? journey?.sems?.[n]?.v;
    if (sem && Object.values(sem).some(Boolean)) out[`sem${n}`] = { spi: sem.spi || "", credits: sem.credits || "", courses: sem.courses || "", backlogs: sem.backlogs || "" };
  }
  return out;
}

/** Academic details: the roadmap of stages, and one stage's details. Reading uploaded documents is not built yet. */
export function AcademicTab({ user }: { user: User }) {
  const stored = useApi<ProfileData>("/api/me/profile");
  if (stored.error) return <ErrorState message={stored.error} onRetry={stored.retry} />;
  if (!stored.data) return <LoadingState label="Loading your record" />;
  return <AcademicRecord user={user} kept={(stored.data.academic ?? {}) as Record<string, Vals>} journey={stored.data.journey as Journey | undefined} />;
}

type Journey = { cards?: { cur?: { v?: Vals } }; sems?: Record<string, { v?: Vals }> };

function AcademicRecord({ user, kept, journey }: { user: User; kept: Record<string, Vals>; journey?: Journey }) {
  const stages = stagesOf(user);
  const [picked, setPicked] = useState("sem" + user.semester);
  const [values, setValues] = useState(() => ({ ...recordOf(user, journey), ...kept }));
  const [savedIds, setSavedIds] = useState<string[]>(() => Object.keys({ ...recordOf(user, journey), ...kept }));
  // What the account holds: a save adds this stage to it, so other stages with unsaved edits keep their saved values.
  const [record, setRecord] = useState(values);
  const stage = stages.find((s) => s.id === picked) ?? stages[0];
  const editable = stage.status === "done";
  const here = stages.findIndex((s) => s.status === "current");
  const value = (key: string) => values[stage.id]?.[key] ?? "";
  const done = stages.filter((s) => s.status === "done").length;

  async function save() {
    const next = { ...record, [stage.id]: values[stage.id] ?? {} };
    if (!(await saveSection("academic", next, stage.title))) return;
    setRecord(next);
    setSavedIds((ids) => (ids.includes(stage.id) ? ids : [...ids, stage.id]));
  }

  return (
    <div className="grid grid-cols-1 gap-[18px]">
      <TabHeading title="Academic details" hint="Your academic record, stage by stage. Upload a marksheet or grade card on any stage and Polaris fills in the details for you." />

      <Card aria-labelledby="rm-h" className="grid gap-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 id="rm-h" className="text-base font-extrabold text-ink">Your academic roadmap · {savedIds.length} of {done} records added</h3>
          <div aria-hidden className="flex gap-4 text-xs font-semibold text-sub">
            <span className="flex items-center gap-1.5"><span className="size-3 rounded-full bg-ink" />Completed</span>
            <span className="flex items-center gap-1.5"><span className="size-3 rounded-full border-[3px] border-ink bg-surface" />Current</span>
            <span className="flex items-center gap-1.5"><span className="size-3 rounded-full border border-dashed border-faint" />Upcoming</span>
          </div>
        </div>
        <div className="overflow-x-auto pb-2">
          <ol aria-label="Milestones in order" className="flex w-max items-start pt-6">
            {stages.map((s, i) => {
              const isDone = s.status === "done", isNow = s.status === "current";
              return (
                <li key={s.id} className="relative flex items-start">
                  {i > 0 && <span aria-hidden className={cn("mt-[31px] h-0 w-7 flex-none", i <= here ? "border-t-[3px] border-ink" : "border-t-2 border-dashed border-faint")} />}
                  {isNow && <span className="absolute -top-5 left-1/2 -translate-x-1/2 text-[12px] font-extrabold whitespace-nowrap text-ink">You are here</span>}
                  <button type="button" data-no-motion onClick={() => setPicked(s.id)} aria-pressed={s.id === picked}
                    aria-label={`${s.title}, ${s.period}, ${isDone ? "completed" : isNow ? "current, you are here" : "upcoming"}`}
                    className={cn("flex min-h-[150px] w-[136px] flex-col items-center gap-2 rounded-[18px] px-2 py-2.5 text-center hover:bg-fill", s.id === picked && "bg-surface shadow-[0_0_0_2px_var(--color-ink)] hover:bg-surface")}>
                    <span aria-hidden className={cn("grid size-[42px] place-items-center rounded-full text-[15px] leading-none font-bold",
                      isDone ? "bg-ink text-white" : isNow ? "border-4 border-ink bg-surface text-ink shadow-[0_0_0_6px_rgba(41,41,41,0.12)]" : "border-2 border-dashed border-faint bg-surface text-muted")}>{s.glyph}</span>
                    <strong className="text-[13.5px] leading-tight text-ink">{s.title}</strong>
                    <span className="text-xs text-muted">{s.period}</span>
                  </button>
                </li>
              );
            })}
          </ol>
        </div>
      </Card>

      <article id="stage-panel" aria-labelledby="md-h" className="grid gap-4 rounded-2xl border border-line bg-surface p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 id="md-h" className="flex items-center gap-2 text-lg font-extrabold text-ink">
              {stage.title}
              {savedIds.includes(stage.id) && <span role="img" aria-label="Completed" title="Completed" className="grid size-5 place-items-center rounded-full bg-ink text-white"><Check aria-hidden className="size-3" /></span>}
            </h3>
            <p className="text-[13px] text-muted">{stage.period}</p>
          </div>
          {editable && <ComingSoonButton variant="secondary"><Upload aria-hidden className="size-4" />{stage.id.startsWith("sem") ? "Upload grade card" : stage.id === "ug" ? "Upload documents" : "Upload marksheet"}</ComingSoonButton>}
        </div>
        {editable ? (
          <>
            <div className="grid gap-x-5 gap-y-4 [grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr))]">
              {stage.fields.map(([key, label, placeholder]) => (
                <TextField key={`${stage.id}-${key}`} label={label} placeholder={placeholder} value={value(key)}
                  onChange={(e) => { setValues((v) => ({ ...v, [stage.id]: { ...v[stage.id], [key]: e.target.value } })); setSavedIds((ids) => ids.filter((x) => x !== stage.id)); }} />
              ))}
            </div>
            <div>
              <p className={EYEBROW}>Documents</p>
              <p className="mt-1.5 text-[13px] text-muted">No documents yet. Upload a marksheet or grade card and Polaris fills in the fields above.</p>
            </div>
            <div className="flex items-center justify-end gap-3">
              {savedIds.includes(stage.id) && <span className="mr-auto flex items-center gap-1.5 text-[13px] font-semibold text-sub"><Check aria-hidden className="size-4" />Saved</span>}
              <Button variant="accent" onClick={() => void save()} disabled={savedIds.includes(stage.id)}>Save</Button>
            </div>
          </>
        ) : (
          <p className="text-sm text-sub">{stage.status === "current" ? "This semester is under way. You’ll be able to add its grade card once results are out." : "This semester hasn’t started yet. You’ll be able to add its grade card once it’s under way."}</p>
        )}
      </article>
    </div>
  );
}
