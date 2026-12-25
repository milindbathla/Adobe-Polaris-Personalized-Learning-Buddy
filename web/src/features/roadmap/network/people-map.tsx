"use client";

import { useState } from "react";
import { cn } from "@/lib/cn";
import type { Person, Ring } from "../types";
import { RINGS, status, FilterChip } from "./shared";

/** Ring radius as a percentage of the square. Closer rings are easier to reach. */
const RADIUS: Record<Ring, number> = { alumni: 19, industry: 31, research: 43 };

function point(p: Person) {
  const a = (p.angle * Math.PI) / 180;
  const at = (v: number) => Math.round((50 + v * RADIUS[p.ring]) * 100) / 100;
  return { x: at(Math.sin(a)), y: at(-Math.cos(a)) };
}

export function PeopleMap({ people, you, top, onWhy }: { people: Person[]; you: string; top?: string; onWhy: (id: string) => void }) {
  const [ring, setRing] = useState<Ring | "all">("all");
  const shown = people.filter((p) => ring === "all" || p.ring === ring);

  return (
    <section aria-labelledby="people-map" className="flex min-w-0 flex-col gap-3 rounded-2xl border border-line bg-surface p-5">
      <div>
        <h2 id="people-map" className="text-lg font-extrabold">Your people map</h2>
        <p className="text-[13px] text-muted">Closer rings are easier to reach. Lines show who you have reached out to or follow.</p>
      </div>
      <div role="group" aria-label="Filter people" className="flex flex-wrap gap-1.5">
        <FilterChip pressed={ring === "all"} onClick={() => setRing("all")}>All</FilterChip>
        {(Object.keys(RINGS) as Ring[]).map((r) => <FilterChip key={r} pressed={ring === r} onClick={() => setRing(r)}>{r === "research" ? "Researchers" : RINGS[r]}</FilterChip>)}
      </div>

      <div className="relative mx-auto aspect-square w-full max-w-[520px]">
        <svg aria-hidden viewBox="0 0 100 100" className="absolute inset-0 size-full fill-none">
          {(Object.keys(RADIUS) as Ring[]).map((r) => (
            <g key={r}>
              <circle cx={50} cy={50} r={RADIUS[r]} strokeWidth={0.25} className="stroke-line-strong" />
              <text x={50} y={50 - RADIUS[r] - 1} textAnchor="middle" className="fill-muted text-[2.2px] font-bold tracking-[0.2px] uppercase">{RINGS[r]}</text>
            </g>
          ))}
          {shown.filter((p) => p.markedAt).map((p) => (
            <line key={p.id} x1={50} y1={50} x2={point(p).x} y2={point(p).y} strokeWidth={0.35} className="stroke-text" />
          ))}
        </svg>
        <span className="absolute top-1/2 left-1/2 grid size-14 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full bg-ink text-center text-white">
          <span className="text-xs font-extrabold">You<span className="block text-[12px] font-normal">{you}</span></span>
        </span>
        {shown.map((p) => (
          <button key={p.id} type="button" onClick={() => onWhy(p.id)} aria-label={`${p.name}, ${RINGS[p.ring]}, ${status(p)}. Why this person?`}
            style={{ left: `${point(p).x}%`, top: `${point(p).y}%` }}
            className="group absolute size-8 -translate-x-1/2 -translate-y-1/2 rounded-full">
            <span className={cn("grid size-8 place-items-center rounded-full border text-[12px] font-extrabold group-hover:scale-110",
              p.markedAt ? "border-ink bg-ink text-white" : "border-faint bg-surface text-text",
              p.id === top && "outline-2 outline-offset-2 outline-ink")}>{p.initials}</span>
            <span className="absolute top-full left-1/2 -translate-x-1/2 text-[12px] font-bold whitespace-nowrap">{p.name}</span>
          </button>
        ))}
      </div>

      <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        <span className="flex items-center gap-1.5"><span aria-hidden className="size-2.5 rounded-full bg-ink" />Reached out or following</span>
        <span className="flex items-center gap-1.5"><span aria-hidden className="size-2.5 rounded-full border border-faint" />Suggested</span>
        <span>People are fictional placeholders.</span>
      </p>
    </section>
  );
}
