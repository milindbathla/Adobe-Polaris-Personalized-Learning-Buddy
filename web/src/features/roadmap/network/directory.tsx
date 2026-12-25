"use client";

import { Search } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { EmptyState } from "@/components/ui/states";
import type { Person, Ring } from "../types";
import { Avatar, MarkButton, Profiles, RINGS, status, FilterChip } from "./shared";

const COLUMNS = ["Person", "Ring", "Status", "Why they help your goal", "Profiles", "Your progress"];

export function Directory({ people, onWhy, onToggle }: { people: Person[]; onWhy: (id: string) => void; onToggle: (id: string) => void }) {
  const [ring, setRing] = useState<Ring | "all">("all");
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const shown = people.filter((p) => (ring === "all" || p.ring === ring) && `${p.name} ${p.role} ${p.why} ${RINGS[p.ring]}`.toLowerCase().includes(q));

  return (
    <section aria-labelledby="directory" className="min-w-0 rounded-2xl border border-line bg-surface p-5">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <div>
          <h2 id="directory" className="text-lg font-extrabold">People for your goal</h2>
          <p className="text-[13px] text-muted">Sample profiles. People are fictional.</p>
        </div>
        <div role="group" aria-label="Filter people" className="flex flex-wrap gap-1.5">
          <FilterChip pressed={ring === "all"} onClick={() => setRing("all")}>All {people.length}</FilterChip>
          {(Object.keys(RINGS) as Ring[]).map((r) => (
            <FilterChip key={r} pressed={ring === r} onClick={() => setRing(r)}>{RINGS[r]} {people.filter((p) => p.ring === r).length}</FilterChip>
          ))}
        </div>
        <label className="ml-auto flex h-9 w-full max-w-64 items-center gap-2 rounded-full border border-line px-3 focus-within:border-text">
          <Search aria-hidden className="size-4 text-faint" />
          <span className="sr-only">Search people</span>
          <input type="search" name="people" autoComplete="off" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search name, company, field…" className="min-w-0 flex-1 bg-transparent text-sm" />
        </label>
      </div>
      <p role="status" className="sr-only">{shown.length} people shown</p>
      {shown.length === 0 ? <EmptyState title="No one matches" hint="Try another name or filter." /> : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] text-left text-[13px]">
            <thead>
              <tr className="border-b border-line text-xs text-muted">
                {COLUMNS.map((c) => <th key={c} scope="col" className="px-2 py-2 font-bold">{c}</th>)}
              </tr>
            </thead>
            <tbody>
              {shown.map((p) => (
                <tr key={p.id} className="border-b border-fill hover:bg-page">
                  <th scope="row" className="px-2 py-2.5 font-normal">
                    <span className="flex items-center gap-2.5">
                      <Avatar person={p} />
                      <span><b className="block">{p.name}</b><span className="text-xs text-muted">{p.role}</span></span>
                    </span>
                  </th>
                  <td className="px-2">{RINGS[p.ring]}</td>
                  <td className="px-2"><Chip tone={p.markedAt ? "solid" : "soft"}>{status(p)}</Chip></td>
                  <td className="max-w-56 px-2">{p.why}</td>
                  <td className="px-2"><Profiles person={p} /></td>
                  <td className="px-2">
                    <span className="flex items-center gap-1.5">
                      <MarkButton person={p} onToggle={onToggle} className="w-44" />
                      <Button variant="ghost" size="sm" aria-label={`Why ${p.name}?`} onClick={() => onWhy(p.id)}><BuddyMark aria-hidden className="size-3.5" />Why?</Button>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
