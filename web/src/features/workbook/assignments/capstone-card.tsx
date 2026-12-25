"use client";

import { Rocket } from "lucide-react";
import { useState } from "react";
import { sliderFill } from "@/components/ui/slider-fill";
import { Button } from "@/components/ui/button";
import { ProgressBar } from "@/components/ui/progress";
import { RichText } from "@/components/ui/rich-text";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import type { Capstone } from "@/server/backend/practice";
import { Panel } from "../shared/ui";

const running = (p: Capstone) => p.status === "todo" || p.status === "in_progress";

/** D79: the monthly capstone project. One runs at a time for a month, then moves to completed; the student checks in
 *  on it as they go. Written by Buddy from the student's goal and courses. */
export function CapstoneCard() {
  const { data, retry } = useApi<{ projects: Capstone[] }>("/api/workbook/capstone");
  const [making, setMaking] = useState(false);
  if (!data) return null;
  const current = data.projects.find(running);
  const past = data.projects.filter((p) => !running(p));

  async function make() {
    setMaking(true);
    try {
      const r = await api<{ project: Capstone | null; note?: string }>("/api/workbook/capstone", { method: "POST", body: "{}" });
      if (!r.project) toast.info(r.note ?? "No project right now.");
      retry();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The project couldn’t be written right now.");
    }
    setMaking(false);
  }

  return (
    <Panel title="Capstone project" aside="One a month, built around your goal">
      {current ? <Current p={current} onChanged={retry} /> : (
        <div className="flex flex-wrap items-center gap-3 px-3 py-4">
          <Rocket aria-hidden className="size-5 text-sub" />
          <p className="min-w-0 flex-1 basis-60 text-sm text-sub">No project running. Polaris can write this month’s from your goal and courses.</p>
          <Button variant="accent" size="sm" disabled={making} onClick={() => void make()}>{making ? "Writing it…" : "Get this month’s project"}</Button>
        </div>
      )}
      {past.length > 0 && (
        <details className="border-t border-line px-3 py-2 text-sm">
          <summary className="cursor-pointer text-sub">Completed projects ({past.length})</summary>
          <ul className="mt-2 grid gap-1">
            {past.map((p) => { const ci = p.extra?.checkins ?? []; const pct = [...ci].reverse().find((c) => c.progress !== null)?.progress;
              return <li key={p.assignment_id} className="text-sub">{p.extra?.month ?? ""} · {p.title}{pct != null ? ` · ${pct}%` : ""}</li>; })}
          </ul>
        </details>
      )}
    </Panel>
  );
}

function Current({ p, onChanged }: { p: Capstone; onChanged: () => void }) {
  const checkins = p.extra?.checkins ?? [];
  const last = [...checkins].reverse().find((c) => c.progress !== null)?.progress ?? 0;
  const [note, setNote] = useState("");
  const [progress, setProgress] = useState(String(last));
  const [pending, setPending] = useState(false);

  async function checkin() {
    setPending(true);
    try {
      await api(`/api/workbook/capstone/${encodeURIComponent(p.assignment_id)}/checkin`, { method: "POST",
        body: JSON.stringify({ note, progress: progress === "" ? undefined : Number(progress) }) });
      toast.success(progress === "100" ? "Check-in saved. Project marked complete." : "Check-in saved.");
      setNote("");
      onChanged();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The check-in wasn’t saved.");
    }
    setPending(false);
  }

  // The stored description is the summary followed by "Milestones:" lines; the milestones also come as a list.
  const summary = p.description.split(/\n\s*Milestones:/)[0].trim();
  const milestones = (p.extra?.milestones ?? []).map((m) => m.replace(/^(\s*week\s*\d+\s*[:.\-]\s*)+/i, ""));

  return (
    <div className="grid gap-3 px-3 py-4">
      <div className="flex flex-wrap items-baseline gap-2">
        <b className="text-base text-ink">{p.title}</b>
        {p.due_at && <span className="text-xs text-muted">until {new Date(p.due_at).toLocaleDateString()}</span>}
      </div>
      <RichText text={summary} className="text-sm text-sub" />
      <details className="group text-sm">
        <summary className="cursor-pointer text-xs font-bold text-accent">Weekly milestones and deliverables</summary>
        <div className="mt-2 grid gap-2">
          {milestones.length > 0 && (
            <ol className="grid gap-1 text-sm text-sub">
              {milestones.map((m, i) => <li key={m}><b className="text-ink">Week {i + 1}</b> {m}</li>)}
            </ol>
          )}
          {p.deliverables.length > 0 && (
            <p className="text-xs text-muted">Deliverables: {p.deliverables.map((d) => d.name).join(" · ")}</p>
          )}
        </div>
      </details>
      <ProgressBar value={last} label={`${last}% done`} />
      {checkins.length > 0 && (
        <ul className="grid gap-1 text-xs text-sub">
          {[...checkins].reverse().slice(0, 4).map((c) => (
            <li key={c.at}>{new Date(c.at).toLocaleDateString()} · {c.progress !== null ? `${c.progress}% · ` : ""}{c.note}</li>
          ))}
        </ul>
      )}
      <div className="grid gap-2 rounded-xl bg-fill p-3">
        <label className="text-xs font-bold text-sub" htmlFor={`ci-${p.assignment_id}`}>Check in</label>
        <textarea id={`ci-${p.assignment_id}`} value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={2000}
          placeholder="What did you get done? What’s blocking you?" className="rounded-lg border border-line bg-surface p-2 text-sm" />
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs text-muted" htmlFor={`pg-${p.assignment_id}`}>Done so far</label>
          <input id={`pg-${p.assignment_id}`} type="range" min={0} max={100} step={5} value={progress} onChange={(e) => setProgress(e.target.value)}
            aria-valuetext={`${progress}%`} className="slider h-9 w-48 max-w-full text-teal" style={sliderFill(Number(progress))} />
          <output htmlFor={`pg-${p.assignment_id}`} className="w-11 text-sm font-bold tabular-nums">{progress}%</output>
          <Button variant="accent" size="sm" className="ml-auto" disabled={pending || !note.trim()} onClick={() => void checkin()}>Save check-in</Button>
        </div>
      </div>
    </div>
  );
}
