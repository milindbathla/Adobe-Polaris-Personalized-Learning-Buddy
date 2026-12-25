"use client";

import { ArrowUpRight } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { ProgressBar } from "@/components/ui/progress";
import { EmptyState } from "@/components/ui/states";
import { notify } from "@/components/ui/toast";
import { cn } from "@/lib/cn";
import { DEMO_NOW } from "@/lib/constants";
import type { Network, PlanItem, Ring } from "../types";
import { Directory } from "./directory";
import { PeopleMap } from "./people-map";
import { Avatar, MarkButton, Profiles, RINGS, verb } from "./shared";
import { WhyDialog } from "./why-dialog";

export type NetworkMode = "map" | "directory";

const percent = (value: number, total: number) => (total ? Math.min(100, (value / total) * 100) : 0);

function stats({ people, warmIntroTarget, monthlyAim }: Network) {
  const marked = people.filter((p) => p.markedAt);
  const thisMonth = marked.filter((p) => {
    const at = new Date(p.markedAt!);
    return at.getMonth() === DEMO_NOW.getMonth() && at.getFullYear() === DEMO_NOW.getFullYear();
  }).length;
  const warm = people.filter((p) => p.warmIntro).length;
  const byRing = (Object.keys(RINGS) as Ring[]).map((r) => `${marked.filter((p) => p.ring === r).length} ${RINGS[r].toLowerCase()}`).join(", ");
  const left = people.length - marked.length;
  return [
    { label: "Reached out", value: marked.length, unit: "people", note: `You marked them: ${byRing}`, bar: percent(marked.length, people.length) },
    { label: "Suggested", value: left, unit: "people", note: `Still to reach, of ${people.length} suggested`, bar: percent(left, people.length) },
    { label: "Warm intros", value: warm, unit: `of ${warmIntroTarget}`, note: "Needed for referrals by 2028", bar: percent(warm, warmIntroTarget) },
    { label: "Marked this month", value: thisMonth, unit: "people", note: `Your aim is ${monthlyAim} a month`, bar: percent(thisMonth, monthlyAim) },
  ];
}

export function NetworkView({ data, setData, mode, onMode, steps, onStep }: {
  data: Network;
  setData: (data: Network) => void;
  mode: NetworkMode;
  onMode: (mode: NetworkMode) => void;
  steps: PlanItem[];
  onStep: (id: string) => void;
}) {
  const [why, setWhy] = useState<string | null>(null);
  const { people } = data;
  if (!people.length) return <EmptyState title="No suggestions yet" hint="Set a goal to see people who can help." />;

  const person = people.find((p) => p.id === why);
  const next = data.next.flatMap((id) => people.find((p) => p.id === id) ?? []);
  const top = next.find((p) => !p.markedAt)?.id;

  // Kept locally; nothing is sent to anyone.
  function toggle(id: string) {
    const target = people.find((p) => p.id === id)!;
    const markedAt = target.markedAt ? undefined : DEMO_NOW.toISOString();
    setData({ ...data, people: people.map((p) => (p.id === id ? { ...p, markedAt } : p)) });
    notify(markedAt ? `${target.name} marked as ${verb(target).toLowerCase()}.` : `Mark removed for ${target.name}.`);
  }

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {stats(data).map((s) => (
          <div key={s.label} className="flex flex-col gap-1 rounded-2xl border border-line bg-surface p-4">
            <dt className="text-[13px] text-muted">{s.label}</dt>
            <dd className="flex flex-1 flex-col gap-1">
              <span className="text-3xl font-extrabold text-ink tabular-nums">{s.value} <span className="text-sm font-normal text-muted">{s.unit}</span></span>
              <span className="mb-1 text-xs text-muted">{s.note}</span>
              <ProgressBar value={s.bar} label={s.label} className="mt-auto" />
            </dd>
          </div>
        ))}
      </dl>

      {mode === "directory" ? <Directory people={people} onWhy={setWhy} onToggle={toggle} /> : (
        <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_400px]">
          <PeopleMap people={people} you={data.you} top={top} onWhy={setWhy} />
          <section aria-labelledby="reach-next" className="flex flex-col gap-3 rounded-2xl border border-line bg-surface p-4">
            <div className="flex items-start gap-3">
              <div className="mr-auto">
                <h2 id="reach-next" className="text-lg font-extrabold">Who to reach next</h2>
                <p className="text-[13px] text-muted">Ranked by fit with your goal</p>
              </div>
              <button type="button" aria-label="Open directory" onClick={() => onMode("directory")} className="grid size-8 place-items-center rounded-full border border-line-strong hover:bg-fill">
                <ArrowUpRight aria-hidden className="nudge-x size-3.5" />
              </button>
            </div>
            <ol className="grid gap-3">
              {next.map((p) => (
                <li key={p.id} className={cn("flex flex-col gap-2 rounded-xl border p-3", p.id === top ? "border-[1.5px] border-ink" : "border-line")}>
                  <div className="flex items-center gap-2.5">
                    <Avatar person={p} />
                    <span className="min-w-0 flex-1">
                      <b className="block text-sm">{p.name}</b>
                      <span className="block truncate text-xs text-muted">{p.role}</span>
                    </span>
                    <Chip>{RINGS[p.ring]}</Chip>
                  </div>
                  <p className="text-[13px]">{p.why}</p>
                  <Profiles person={p} />
                  <div className="flex flex-wrap gap-2">
                    <Button variant="secondary" size="sm" className="flex-1 border!" aria-label={`Why this person? ${p.name}`} onClick={() => setWhy(p.id)}>
                      <BuddyMark aria-hidden className="size-3.5" />Why this person?
                    </Button>
                    <MarkButton person={p} onToggle={toggle} className="flex-1" />
                  </div>
                </li>
              ))}
            </ol>
          </section>
        </div>
      )}
      {person && <WhyDialog key={person.id} person={person} steps={steps} onStep={onStep} onToggle={toggle} onClose={() => setWhy(null)} />}
    </div>
  );
}
