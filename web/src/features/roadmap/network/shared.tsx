"use client";

import { Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";
import type { Person, Ring } from "../types";

export const RINGS: Record<Ring, string> = { alumni: "Alumni", industry: "Industry", research: "Research" };

/** Researchers are followed; everyone else is reached out to. */
export const verb = (p: Person) => (p.ring === "research" ? "Following" : "Reached out");
export const status = (p: Person) => (p.markedAt ? verb(p) : "Suggested");

export function Avatar({ person, className }: { person: Person; className?: string }) {
  return (
    <span aria-hidden className={cn("grid size-9 shrink-0 place-items-center rounded-full text-[12px] font-extrabold",
      person.markedAt ? "bg-ink text-white" : "bg-fill text-text", className)}>
      {person.initials}
    </span>
  );
}

/** Profile labels. People are fictional, so there is nowhere to link to: plain text, not buttons. */
export function Profiles({ person }: { person: Person }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {["LinkedIn", person.site].map((site) => (
        <span key={site} className="inline-flex h-7 items-center rounded-full border border-line bg-surface px-2.5 text-xs font-semibold whitespace-nowrap text-sub">
          {site}
        </span>
      ))}
    </div>
  );
}

export function MarkButton({ person, onToggle, className }: { person: Person; onToggle: (id: string) => void; className?: string }) {
  const marked = Boolean(person.markedAt);
  const label = marked ? verb(person) : `Mark as ${verb(person).toLowerCase()}`;
  return (
    <Button size="sm" variant={marked ? "secondary" : "primary"} aria-pressed={marked} aria-label={`${label}, ${person.name}`}
      onClick={() => onToggle(person.id)} className={className}>
      {marked && <Check aria-hidden className="size-3.5" />}{label}
    </Button>
  );
}

export function FilterChip({ pressed, onClick, children }: { pressed: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" aria-pressed={pressed} onClick={onClick}
      className={cn("h-8 rounded-full border px-3 text-[13px] font-semibold", pressed ? "border-text bg-text text-white" : "border-line bg-surface text-sub hover:bg-hover")}>
      {children}
    </button>
  );
}
