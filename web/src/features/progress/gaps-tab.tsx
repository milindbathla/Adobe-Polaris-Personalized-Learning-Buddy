import Link from "next/link";
import { Button, buttonClass } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { CountUp } from "@/components/ui/count-up";
import { band, Meter, ProgressBar, Ring } from "@/components/ui/progress";
import { Chip } from "@/components/ui/chip";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";
import { PlanPreviewDrawer } from "@/features/roadmap/plan-preview";
import { ROUTES } from "@/lib/constants";
import { stagger } from "./panel";
import type { ProgressData } from "./types";

/** A focus area onto the student's Workbook: a practice quiz on the skill due in a week, and a short-term goal. */
async function addFocus(f: { title: string; skillId: string }) {
  try {
    await api("/api/progress/focus", { method: "POST", body: JSON.stringify({ skillId: f.skillId, title: f.title }) });
    toast.success(`Added: a practice quiz on ${f.title} due in a week, and a goal on your dashboard.`);
  } catch (e) {
    toast.error(e instanceof ApiError && e.detail ? e.detail : "It couldn’t be added to your plan.");
  }
}

const heading = "text-lg font-extrabold text-ink";

export function GapsTab({ data }: { data: ProgressData }) {
  const router = useRouter();
  const [preview, setPreview] = useState(false);
  const { readiness, strengths, skillGaps, gaps, focus } = data;

  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <p className="mr-auto text-[13px] text-muted">{data.student}</p>
        <Button variant="secondary" size="sm" onClick={() => router.push(`${ROUTES.dashboard}#goals-heading`)}>Edit goal</Button>
        <Button variant="accent" size="sm" onClick={() => setPreview(true)}>Generate plan</Button>
        {preview && <PlanPreviewDrawer onClose={() => setPreview(false)} />}
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card aria-labelledby="readiness-heading" className="flex min-w-0 flex-col items-center gap-3 text-center">
          <h2 id="readiness-heading" className={`${heading} self-start`}>Goal readiness</h2>
          <Ring value={readiness.value} size={148} stroke={14} arc="stroke-accent">
            <CountUp value={readiness.value} suffix="%" className="text-3xl font-extrabold text-ink" />
          </Ring>
          <p className="text-sm font-semibold text-ink">{readiness.target}</p>
        </Card>

        <Card aria-labelledby="strengths-heading" className="min-w-0">
          <h2 id="strengths-heading" className={heading}>Strengths</h2>
          {!strengths.length && <p className="mt-3 text-sm text-muted">No graded answers yet.</p>}
          <ul className="mt-3 grid gap-3">
            {strengths.map((s) => (
              <li key={s.title} className="rounded-xl border border-hover px-3.5 py-2.5">
                <b className="block text-sm text-ink">{s.title}</b>
                <span className="text-xs text-muted">{s.detail}</span>
              </li>
            ))}
          </ul>
        </Card>

        <Card aria-labelledby="skills-heading" className="min-w-0">
          <h2 id="skills-heading" className={heading}>Skill gaps</h2>
          <ul className="mt-3 grid gap-3.5">
            {skillGaps.map((s, i) => (
              <li key={s.name} className="grid gap-1">
                <span className="flex items-center gap-2 text-sm">
                  <b className="min-w-0 text-ink">{s.name}</b>
                  <span className="ml-auto flex shrink-0 items-center gap-2">
                    <Chip tone={band(s.have).tone}>{band(s.have).word}</Chip>
                    <CountUp value={s.have} suffix="%" className="w-11 text-right font-bold text-ink tabular-nums" />
                  </span>
                </span>
                <Meter value={s.have} label={s.name} className={stagger(i)} />
                <span className="text-xs text-muted">{s.note}</span>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <Card aria-labelledby="criteria-heading">
        <h2 id="criteria-heading" className={heading}>Readiness by criterion</h2>
        <ul className="mt-3 grid gap-x-8 gap-y-2.5 md:grid-cols-2">
          {gaps.map((c, i) => (
            <li key={`${c.criterion}-${i}`} className="grid grid-cols-[minmax(0,10rem)_1fr_3rem] items-center gap-3 text-sm">
              <span className="truncate">{c.criterion}</span>
              <ProgressBar value={c.met} label={c.criterion} className={stagger(i)} />
              <b className="text-right text-ink tabular-nums"><CountUp value={c.met} suffix="%" /></b>
            </li>
          ))}
        </ul>
      </Card>

      <section aria-labelledby="focus-heading">
        <h2 id="focus-heading" className={heading}>Focus areas</h2>
        <ol className="mt-3 grid gap-4 md:grid-cols-3">
          {focus.map((f, i) => (
            <li key={f.title} className="flex min-w-0 flex-col items-start gap-2 rounded-2xl border border-line bg-surface p-4">
              <h3 className="font-bold text-ink">{i + 1}. {f.title}</h3>
              <p className="text-[13px] text-muted">{f.why}</p>
              {f.code ? (
                <Link href={ROUTES.course(f.code)} className={buttonClass({ variant: "secondary", size: "sm", className: "mt-auto" })}><span className="link-draw">Open {f.code}</span></Link>
              ) : (
                <Button variant="secondary" size="sm" className="mt-auto" aria-label={`Add to plan: ${f.title}`} onClick={() => void addFocus(f)}>
                  Add to plan
                </Button>
              )}
            </li>
          ))}
        </ol>
      </section>
    </>
  );
}
