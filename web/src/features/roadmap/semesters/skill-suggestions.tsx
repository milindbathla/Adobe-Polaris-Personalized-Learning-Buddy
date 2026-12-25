"use client";

import type { SkillSuggestion } from "../types";
import { DARK, LABEL, PILL } from "./shared";

/** What the engine can add now. With `onReplace` it is the "available to replace it" list of one skill. */
export function SkillSuggestionList({ list, error, onAdd, onReplace }: {
  /** Undefined while loading. */
  list: SkillSuggestion[] | undefined;
  error?: string | null;
  onAdd: (s: SkillSuggestion) => void;
  onReplace?: (s: SkillSuggestion) => void;
}) {
  return (
    <section className="flex flex-col gap-2">
      <h4 className={LABEL}>{onReplace ? "Available to replace it" : "Recommended skills"}</h4>
      {!list && <p className="text-[13px] text-muted">{error ?? "Looking for recommendations…"}</p>}
      {list?.length === 0 && <p className="text-[13px] text-muted">No more recommendations right now.</p>}
      <ul className="grid gap-2">
        {list?.map((s) => (
          <li key={s.skill_id} className="flex flex-wrap items-center gap-3 rounded-xl border border-accent/40 bg-accent/10 p-3">
            <div className="mr-auto min-w-0 flex-1 basis-40">
              <span className="text-[11px] font-extrabold text-sub">Skill{s.essential ? " · needed most" : ""}</span>
              <b className="block text-sm">{s.name}</b>
              <span className="block text-xs text-sub">Starts with {s.starts_with}</span>
              <span className="block text-xs text-muted">{s.prerequisites.length ? `Prerequisites met: ${s.prerequisites.map((p) => p.name).join(", ")}` : "No prerequisites"}</span>
            </div>
            <div className="flex flex-col gap-1.5">
              {onReplace && <button type="button" className={`${DARK} h-8! text-[13px]!`} onClick={() => onReplace(s)} aria-label={`Replace with ${s.name}`}>Replace</button>}
              <button type="button" className={`${PILL} h-8! justify-center text-[13px]!`} onClick={() => onAdd(s)} aria-label={`Add ${s.name}`}>{onReplace ? "Add as new" : "Add"}</button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
