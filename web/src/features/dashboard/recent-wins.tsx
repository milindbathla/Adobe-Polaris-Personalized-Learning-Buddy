"use client";

import { CircleCheck, CircleHelp, Star } from "lucide-react";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import type { ResumeItem } from "./types";

interface Win { id: string; title: string; kind: string; when: string; Icon: typeof Star; tone: string }

/** Recent achievements, worked out from the student's own recent work: a quiz scored well, a skill finished. */
function winsFrom(items: ResumeItem[]): Win[] {
  const wins: Win[] = [];
  for (const it of items) {
    const when = it.context.split("·")[1]?.trim() ?? "";
    if (it.kind === "quiz" && (it.progress ?? 0) >= 80) {
      wins.push({ id: it.id, title: `${it.progress}% in ${it.title}`, kind: "Milestone", when, Icon: CircleHelp, tone: "bg-[#e9eeff] text-[#2c4bd9]" });
    } else if (it.kind === "skill" && (it.progress ?? 0) >= 100) {
      wins.push({ id: it.id, title: `${it.title} done`, kind: "Skill", when, Icon: CircleCheck, tone: "bg-purple-soft text-purple-ink" });
    }
  }
  return wins.slice(0, 4);
}

export function RecentWins() {
  const { data } = useApi<ResumeItem[]>("/api/dashboard/resume");
  const wins = data ? winsFrom(data) : [];
  if (!wins.length) return null;
  return (
    <ul aria-label="Recent achievements" className="flex max-w-full flex-wrap justify-center gap-2">
      {wins.map(({ id, title, kind, when, Icon, tone }) => (
        <li key={id} className="flex h-11 items-center gap-2 rounded-full border border-white/90 bg-white/85 pr-3.5 pl-1.5 shadow-[0_4px_14px_rgba(120,60,40,0.06)]">
          <span aria-hidden className={cn("grid size-8 shrink-0 place-items-center rounded-full", tone)}><Icon className="size-4" /></span>
          <span className="flex flex-col text-left leading-[1.2]">
            <b className="text-[13px] whitespace-nowrap text-ink">{title}</b>
            <span className="text-[12px] whitespace-nowrap text-muted">{kind}{when ? ` · ${when}` : ""}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}
