"use client";

import { ToggleLabel } from "@/components/ui/toggle-label";
import { Plus, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import type { PlanCard } from "../types";
import { clashes, meetingText, PILL, SUGGESTED, TAG, type Meeting } from "./shared";

interface Hit { code: string; title: string; credits: number; offeredNow: boolean; status: "registered" | "completed" | null; blocked?: string | null }

function Option({ hit, term, taken, onAdd }: { hit: Hit; term: string; taken: PlanCard[]; onAdd: (c: PlanCard) => void }) {
  const [open, setOpen] = useState(false);
  const info = useApi<{ topics: string[]; meetings: Meeting[] }>(`/api/roadmap/course?code=${hit.code}&term=${term}`);
  const meetings = info.data?.meetings ?? [];
  const clash = clashes(meetings, taken);
  return (
    <li className="rounded-[10px] px-3.5 py-1.5" style={SUGGESTED}>
      <div className="flex items-center gap-3">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex min-h-14 min-w-0 flex-1 items-center gap-3 text-left">
          <span translate="no" className={TAG}>{hit.code}</span>
          <span className="min-w-0">
            <b className="block truncate text-sm">{hit.title}</b>
            <span className="block text-xs text-muted">{hit.credits} Credits · {info.data ? meetingText(meetings) : "…"}</span>
            {hit.blocked ? <span className="mt-1 block text-xs font-bold text-[#a8231b]">Can’t add: {hit.blocked}</span>
              : clash.length > 0 && <span className="mt-1 inline-block rounded-full border border-dashed border-line-strong px-2 text-[11px] font-bold text-sub">Clashes with {clash.join(", ")}</span>}
          </span>
        </button>
        <button type="button" disabled={!info.data || !!hit.blocked} className={`${PILL} h-7! text-[13px]!`}
          onClick={() => onAdd({ id: `${term}:${hit.code}`, code: hit.code, title: hit.title, credits: hit.credits, elective: true, topics: info.data!.topics, meetings, weeklyHours: 0 })}>Add</button>
      </div>
      {open && (
        <div className="mt-2 flex flex-wrap gap-1.5 border-t border-line py-2.5">
          {info.data?.topics.length ? info.data.topics.map((t) => <span key={t} className="rounded-full border border-line-strong px-2.5 py-0.5 text-xs font-semibold">{t}</span>)
            : <span className="text-xs text-muted">No syllabus topics on record.</span>}
        </div>
      )}
    </li>
  );
}

/** "Add elective": search the catalogue for a course offered this term. */
export function CourseAdder({ term, taken, onAdd }: { term: string; taken: PlanCard[]; onAdd: (c: PlanCard) => void }) {
  const [shown, setShown] = useState(false);
  const [q, setQ] = useState("");
  const [result, setResult] = useState<{ key: string; hits: Hit[] } | null>(null);
  const key = `q=${encodeURIComponent(q)}&have=${taken.map((c) => c.code).join(",")}`;

  useEffect(() => {
    if (q.trim().length < 2) return;
    const ctl = new AbortController();
    const t = setTimeout(() => {
      api<{ courses: Hit[] }>(`/api/courses/catalogue?${key}`, { signal: ctl.signal })
        .then((r) => setResult({ key, hits: r.courses })).catch(() => undefined);
    }, 250);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [q, key]);

  const have = new Set(taken.map((c) => c.code));
  const hits = q.trim().length >= 2 && result?.key === key ? result.hits.filter((h) => h.offeredNow && h.status !== "completed" && !have.has(h.code)).slice(0, 6) : null;

  return (
    <>
      <button type="button" aria-expanded={shown} onClick={() => setShown(!shown)}
        className="flex h-10 items-center justify-center gap-1.5 rounded-[10px] border-[1.5px] border-dashed border-line-strong text-[13px] font-bold text-sub hover:border-text">
        <ToggleLabel open={shown} close="Back to my courses"><Plus aria-hidden className="size-4" />Add elective</ToggleLabel>
      </button>
      {shown && (
        <div role="group" aria-label="Add an elective" className="flex flex-col gap-2 rounded-xl border border-line bg-fill p-2.5">
          <label className="flex h-9 items-center gap-2 rounded-full border border-line-strong bg-surface px-3">
            <Search aria-hidden className="size-4 text-muted" />
            <input value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off" aria-label="Search the course catalogue" placeholder="Course code or title" className="min-w-0 flex-1 bg-transparent text-sm outline-none" />
          </label>
          {hits?.length === 0 && <p role="status" className="px-1 text-[13px] text-muted">Nothing offered this term matches.</p>}
          {hits && <ul className="grid gap-2">{hits.map((h) => <Option key={h.code} hit={h} term={term} taken={taken} onAdd={(c) => { onAdd(c); setShown(false); setQ(""); }} />)}</ul>}
        </div>
      )}
    </>
  );
}
