"use client";

import { BookOpen, ChevronDown, Ellipsis, File, FileText, Filter, Link2, Video } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ComingSoonButton } from "@/components/ui/coming-soon";
import { cn } from "@/lib/cn";
import type { Resource, ResourceKind } from "../types";

const ICONS: Record<ResourceKind, typeof File> = { File, Video, Reading: BookOpen, Paper: FileText, Link: Link2 };

const READING_INTROS: Record<ResourceKind, string> = {
  File: "Sample pages from this file.",
  Video: "Sample transcript from this video.",
  Reading: "Sample excerpt from this reading.",
  Paper: "Sample abstract of this paper.",
  Link: "Sample preview of this page.",
};

/** Generated placeholder text, shown inline when a note or resource is opened. */
export function SampleReading({ title, kind }: { title: string; kind: ResourceKind }) {
  return (
    <div className="grid gap-2 rounded-xl bg-page px-4 py-3.5 text-sm leading-relaxed text-sub">
      <p className="font-bold text-ink">{READING_INTROS[kind]}</p>
      <p>{title} starts from the definitions, then states the main result and the conditions it needs.</p>
      <p>A worked example follows, one step per line, with a note on the step where mistakes usually happen.</p>
      <p>To check yourself: close this and explain the main result of {title} in two sentences.</p>
    </div>
  );
}

export function ResourceList({ resources }: { resources: Resource[] }) {
  const [openTitle, setOpenTitle] = useState<string | null>(null);
  return (
    <ul>
      {resources.map((r) => {
        const Icon = ICONS[r.kind];
        const open = r.title === openTitle;
        return (
          <li key={r.title}>
            <button type="button" onClick={() => setOpenTitle(open ? null : r.title)} aria-expanded={open}
              className="flex w-full items-center gap-3 rounded-lg py-2 text-left hover:bg-page">
              <span className="grid size-[34px] shrink-0 place-items-center rounded-[9px] bg-fill"><Icon aria-hidden className="size-4" /></span>
              <span className="mr-auto grid min-w-0">
                <span className="truncate text-sm font-semibold">{r.title}</span>
                <span className="text-xs text-muted">{r.kind} · {r.meta}</span>
              </span>
              <ChevronDown aria-hidden className={cn("size-4 shrink-0 text-sub", open && "rotate-180")} />
            </button>
            {open && <SampleReading title={r.title} kind={r.kind} />}
          </li>
        );
      })}
    </ul>
  );
}

export function SectionTitle({ children, aside }: { children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <div className="flex items-center gap-3">
      <h3 className="mr-auto text-[13px] font-bold tracking-wide text-muted">{children}</h3>
      {aside && <span className="text-xs text-muted">{aside}</span>}
    </div>
  );
}

export function CodeChip({ code, children }: { code: string; children: React.ReactNode }) {
  return (
    <span className="flex items-center gap-2">
      <span className="rounded-md bg-fill px-[7px] py-0.5 text-[12px] font-extrabold text-text">{code}</span>
      <span className="font-normal">{children}</span>
    </span>
  );
}

/** [line, soft, ink, mid] colours of a course, as the folder boards use them. Keyed by the TONES hex. */
const TINTS: Record<string, [string, string, string, string]> = {
  "#7479dd": ["#7479dd", "#ecedfb", "#4e53be", "#d3d5f6"],
  "#5cc8c2": ["#5cc8c2", "#e1f5f3", "#1f8e88", "#bfe9e5"],
  "#f2a35c": ["#f2a35c", "#fdefdf", "#c06f22", "#f9d6b5"],
  "#e487ae": ["#e487ae", "#fce9f0", "#b84a7a", "#f5cbdc"],
  "#ae84e6": ["#ae84e6", "#f2ebfc", "#8452c7", "#deccf6"],
  "#3fa89b": ["#3fa89b", "#e2f2ef", "#2c7f75", "#c2e3de"],
  "#2f6bdc": ["#2f6bdc", "#e4ecfa", "#2b62ca", "#c1d3f4"],
  "#e8961c": ["#e8961c", "#fcf1e1", "#946012", "#f8e0bb"],
  "#c2307a": ["#c2307a", "#f7e4ee", "#ba2e75", "#edc1d7"],
  "#4c8c2b": ["#4c8c2b", "#e8f0e3", "#407624", "#c9dcbf"],
  "#7a4a21": ["#7a4a21", "#eee7e2", "#7a4a21", "#d7c9bc"],
  "#4fb6e8": ["#4fb6e8", "#e8f6fc", "#337494", "#cae9f8"],
  "#5b2d9e": ["#5b2d9e", "#eae4f2", "#5b2d9e", "#cec0e2"],
  "#6b7a90": ["#6b7a90", "#eceef1", "#5e6b7f", "#d3d7de"],
};

export type Tint = { line: string; soft: string; ink: string; mid: string; fill: string };

/** Colours for a course tone: `fill` is the folder edge at rest (soft and mid blended), `mid` is the open one.
 *  Each is a CSS variable whose fallback is the light colour, so dark mode can swap them (app/dark.css). */
export function tintOf(tone: { hex: string }): Tint {
  const [line, soft, ink, mid] = TINTS[tone.hex];
  const blend = [1, 3, 5].map((k) => Math.round(parseInt(soft.slice(k, k + 2), 16) * 0.45 + parseInt(mid.slice(k, k + 2), 16) * 0.55).toString(16).padStart(2, "0")).join("");
  const v = (role: string, hex: string) => `var(--tint-${tone.hex.slice(1)}-${role}, ${hex})`;
  return { line, soft: v("soft", soft), ink: v("ink", ink), mid: v("mid", mid), fill: v("fill", `#${blend}`) };
}

/**
 * The boards' stacked folder card: a coloured tab with a curved notch over a white card. Cards in a column overlap
 * by 50px, each one above the one before; `last` leaves the bottom padding that the next card would cover.
 */
export function StackCard({ index, last, tint, tab, selected, label, onClick, head, corner, drawer, root, raised, children }: {
  index: number;
  last: boolean;
  tint: Tint;
  tab: React.ReactNode;
  selected: boolean;
  label: string;
  onClick: () => void;
  /** Buttons above the main button, always shown. */
  head?: React.ReactNode;
  /** Sits in the card's top-right corner, beside the main button (a menu or a remove button). */
  corner?: React.ReactNode;
  /** Shown under the main button while `selected`; may hold its own buttons and links. */
  drawer?: React.ReactNode;
  /** Extra props of the whole card (drag and drop). */
  root?: React.HTMLAttributes<HTMLDivElement>;
  /** Above the cards that overlap it, while its menu is open. */
  raised?: boolean;
  children: React.ReactNode;
}) {
  const edge = 1.5;
  const bg = selected ? tint.mid : tint.fill;
  return (
    <div {...root} className="group relative block w-full drop-shadow-[0_-2px_3px_rgba(0,0,0,0.05)]" style={{ marginTop: index ? -50 : 0, zIndex: raised ? 50 : index + 1 }}>
      <button type="button" tabIndex={-1} aria-hidden data-no-motion onClick={onClick}
        className="relative z-[2] block w-max max-w-full cursor-pointer text-left text-[13px] font-extrabold tracking-[0.02em]"
        style={{ margin: `0 60px -${edge}px 0`, height: 40 + edge, padding: `${edge}px 0 0 ${edge}px`, borderRadius: `${14 + edge}px 0 0 0`, background: bg, color: tint.ink, transition: "background .4s ease-out" }}>
        <span className="block h-10 max-w-[200px] truncate rounded-tl-[14px] bg-surface pr-1 pl-4 leading-10 whitespace-nowrap">{tab}</span>
        <svg aria-hidden width="60" height="49" viewBox="0 0 60 49" className="pointer-events-none absolute top-0 left-full overflow-visible">
          <path d={`M-1.5,0 L0,0 C34,0 26,40 60,40 L61,40 L61,${41 + edge} L-1.5,${41 + edge} Z`} style={{ fill: bg, transition: "fill .4s ease-out" }} />
          <path d={`M-1.5,${edge} L0,${edge} C${34 - 0.775 * edge},${edge} ${26 - 0.625 * edge},${40 + edge} 60,${40 + edge} L61,${40 + edge} L61,${43 + edge} L-1.5,${43 + edge} Z`} style={{ fill: "var(--color-surface)" }} />
        </svg>
      </button>
      <div className="shadow-[0_2px_6px_rgba(0,0,0,0.06)]" style={{ padding: edge, borderRadius: `0 ${14 + edge}px ${14 + edge}px ${14 + edge}px`, background: bg, transition: "background .4s ease-out" }}>
        <div className="relative rounded-tr-2xl rounded-b-2xl bg-surface px-[18px] pt-3.5" style={{ paddingBottom: last ? 20 : 58 }}>
          {head}
          <button type="button" aria-label={label} aria-expanded={selected} data-no-motion onClick={onClick}
            className="flex w-full cursor-pointer flex-col gap-1.5 text-left">
            {children}
          </button>
          {corner}
          {selected && drawer}
        </div>
      </div>
    </div>
  );
}

/** The boards' list card: white, bordered, big heading with a muted note beside it and a count on the right. */
export function Panel({ title, aside, action, bodyClassName = "px-4 pt-3 pb-5", children }: {
  title: React.ReactNode;
  aside?: React.ReactNode;
  action?: React.ReactNode;
  bodyClassName?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="min-w-0 rounded-2xl border border-[#e6e6e6] bg-surface">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 px-5 pt-5 pb-2">
        <h2 className="text-[21px] font-extrabold text-ink">{title}</h2>
        {aside && <span className="text-[15px] text-muted">({aside})</span>}
        {action && <span className="ml-auto self-center">{action}</span>}
      </div>
      <div className={bodyClassName}>{children}</div>
    </section>
  );
}

/** The small grey count beside a card heading. */
export function CountPill({ children }: { children: React.ReactNode }) {
  return <span className="rounded-full bg-fill px-2 py-px text-xs font-bold text-sub">{children}</span>;
}

/** A popup that closes on a press outside it or Escape. */
function useMenu() {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  return { open, setOpen, box };
}

/** The boards' "..." card menu. An item without `onClick` has no backend yet and is shown as coming soon. */
export function CardMenu({ label, items, className, onOpenChange }: {
  label: string;
  items: { label: string; onClick?: () => void }[];
  className?: string;
  onOpenChange?: (open: boolean) => void;
}) {
  const { open, setOpen, box } = useMenu();
  useEffect(() => { onOpenChange?.(open); }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const item = "w-full justify-start! rounded-lg!";
  return (
    <div ref={box} className={className}>
      <button type="button" aria-label={label} aria-haspopup="true" aria-expanded={open} data-no-motion onClick={() => setOpen(!open)}
        className="grid size-8 place-items-center rounded-full text-ink hover:bg-hover">
        <Ellipsis aria-hidden className="size-4" />
      </button>
      {open && (
        <div className="absolute top-9 right-0 z-40 grid w-52 rounded-xl border border-line bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.14)]">
          {items.map((i) => i.onClick
            ? <button key={i.label} type="button" onClick={() => { setOpen(false); i.onClick!(); }} className="h-9 rounded-lg px-2.5 text-left text-sm font-bold text-ink hover:bg-fill">{i.label}</button>
            : <ComingSoonButton key={i.label} variant="ghost" size="sm" className={item}>{i.label}</ComingSoonButton>)}
        </div>
      )}
    </div>
  );
}

/** "All subjects": narrows a tab's list to one course. `codes` holds one entry per listed item. */
export function SubjectFilter({ codes, value, onChange }: { codes: string[]; value: string; onChange: (code: string) => void }) {
  const { open, setOpen, box } = useMenu();
  const options = [["", "All subjects", codes.length], ...[...new Set(codes)].sort().map((c) => [c, c, codes.filter((x) => x === c).length])] as [string, string, number][];
  return (
    <div ref={box} className="relative ml-auto">
      <button type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex h-9 items-center gap-2 rounded-full border border-line-strong bg-surface px-3 text-sm font-bold whitespace-nowrap text-text hover:border-disabled hover:bg-fill">
        <Filter aria-hidden className="size-4" />{value || "All subjects"}<ChevronDown aria-hidden className="size-3.5" />
      </button>
      {open && (
        <div role="menu" aria-label="Filter by subject" className="absolute top-11 right-0 z-40 max-h-72 w-56 overflow-y-auto rounded-[14px] border border-line bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.14)]">
          {options.map(([id, label, n]) => (
            <button key={id} type="button" role="menuitemradio" aria-checked={id === value} data-no-motion onClick={() => { onChange(id); setOpen(false); }}
              className={cn("flex w-full items-center gap-3 rounded-[10px] px-2.5 py-2 text-left text-sm font-bold text-ink hover:bg-fill", id === value && "bg-fill")}>
              <span className="mr-auto">{label}</span>
              <span className="text-xs text-muted">{n}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
