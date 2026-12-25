"use client";

import { Lock, Plus, Search, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/states";
import { type ProfileData, saveSection } from "@/features/profile/saved";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { Registration, RegistrationChange } from "@/server/backend/registration";

interface Hit { code: string; title: string; credits: number; offeredNow: boolean; status: "registered" | "completed" | null; blocked?: string | null }
type Row = { code: string; title: string; credits: number };
type Saved = { finalized?: boolean };

const termName = (t: string) => t.replace(/^(\d{4})-(EVEN|ODD)$/, (_, y, k) => `${k === "ODD" ? "Odd" : "Even"} semester ${y}`);

/**
 * The courses taken this semester, kept apart from the goal plan: view them, add or drop one, and mark the list final.
 * Saving registers them (the backend checks the programme rules and replans). `onSaved` lets onboarding move on.
 */
export function CurrentCourses({ onSaved, onboarding }: { onSaved?: () => void; onboarding?: boolean }) {
  const reg = useApi<Registration>("/api/courses/registration");
  const profile = useApi<ProfileData>("/api/me/profile");
  const finalSaved = (profile.data?.courses as Saved | undefined)?.finalized === true;
  const [draft, setDraft] = useState<Row[] | null>(null);
  const [final, setFinal] = useState<boolean | null>(null);
  const [q, setQ] = useState("");
  const [result, setResult] = useState<{ key: string; hits: Hit[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const rows = draft ?? reg.data?.courses ?? [];
  const isFinal = final ?? finalSaved;
  // Closed by the calendar (the first days of the semester are over), or marked final by the student. A student with
  // no courses yet can still give them once, and onboarding must collect them.
  const closed = !!reg.data?.window?.locked && reg.data.courses.length > 0;
  const locked = closed || (isFinal && !onboarding);
  const day = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
  const credits = rows.reduce((a, c) => a + c.credits, 0);
  const changed = draft !== null && JSON.stringify(draft.map((c) => c.code).sort()) !== JSON.stringify((reg.data?.courses ?? []).map((c) => c.code).sort());

  const key = `q=${encodeURIComponent(q)}&have=${rows.map((c) => c.code).join(",")}`;
  useEffect(() => {
    if (q.trim().length < 2 || locked) return;
    const ctl = new AbortController();
    const t = setTimeout(() => {
      api<{ courses: Hit[] }>(`/api/courses/catalogue?${key}`, { signal: ctl.signal }).then((r) => setResult({ key, hits: r.courses })).catch(() => undefined);
    }, 250);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [q, key, locked]);
  const have = useMemo(() => new Set(rows.map((c) => c.code)), [rows]);
  const hits = q.trim().length >= 2 && result?.key === key
    ? result.hits.filter((h) => h.offeredNow && h.status !== "completed" && !have.has(h.code)).slice(0, 6) : null;

  async function save() {
    setBusy(true);
    setMessage(null);
    try {
      const codes = rows.map((c) => c.code);
      if (changed || !reg.data?.courses.length) {
        const r = await api<RegistrationChange>("/api/courses/registration", { method: "POST", body: JSON.stringify({ courses: codes, commit: true }) });
        if (!r.valid || !r.committed) {
          setMessage({ ok: false, text: `Not saved: ${r.issues.join("; ") || "it would break a programme rule"}` });
          setBusy(false);
          return;
        }
      }
      await saveSection("courses", { finalized: isFinal });
      setDraft(null);
      setFinal(null);
      reg.retry();
      profile.retry();
      window.dispatchEvent(new Event("buddy:changed"));
      setMessage({ ok: true, text: "Your current courses are saved." });
      onSaved?.();
    } catch (e) {
      setMessage({ ok: false, text: e instanceof ApiError && e.detail ? e.detail : "That didn’t work. Try again." });
    }
    setBusy(false);
  }

  if (reg.error) return <EmptyState title="Couldn’t load your courses" hint={reg.error} />;
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2.5">
        <h2 className="mr-auto text-xl font-extrabold">
          {reg.data ? `${termName(reg.data.term)}${reg.data.semester ? ` · Semester ${reg.data.semester}` : ""}` : "This semester"}
        </h2>
        <span className={cn("flex h-7 items-center gap-1 rounded-full px-3 text-xs font-bold", locked ? "bg-[#eaf6ee] text-[#11663a]" : "bg-fill text-sub")}>
          {locked && <Lock aria-hidden className="size-3" />}{closed ? "Locked" : isFinal ? "Final" : "Not final yet"}
        </span>
      </div>

      {reg.data?.window && (
        <p className="rounded-xl bg-fill px-3.5 py-2.5 text-[13px] text-sub">
          {closed ? `Registration closed on ${day(reg.data.window.registrationEnds)}. These courses are fixed for the semester and are used for your schedule and exam prep. Planning only changes the upcoming semesters.`
            : reg.data.window.state === "registration" ? `You can add or change courses until ${day(reg.data.window.registrationEnds)} (the first 10 days of the semester, ${day(reg.data.window.start)} to ${day(reg.data.window.end)}). After that they lock.`
            : reg.data.window.locked ? `Registration closed on ${day(reg.data.window.registrationEnds)}, so add your courses now: this is the one time they can be entered, and then they lock.`
            : `The semester runs ${day(reg.data.window.start)} to ${day(reg.data.window.end)}. You can add courses now or later; they lock ${day(reg.data.window.registrationEnds)}.`}
        </p>
      )}
      {rows.length === 0 && reg.data && <p className="rounded-xl border border-dashed border-line-strong p-4 text-sm text-sub">No courses added yet. Search below for the courses you take this semester.</p>}
      <ul aria-label="Current courses" className="grid gap-2">
        {rows.map((c) => (
          <li key={c.code} className="flex items-center gap-3 rounded-xl border border-line bg-surface px-3.5 py-2.5">
            <span translate="no" className="rounded-md bg-fill px-2 py-0.5 text-xs font-bold text-ink">{c.code}</span>
            <b className="min-w-0 flex-1 truncate text-sm">{c.title}</b>
            <span className="text-xs text-muted">{c.credits} credits</span>
            {!locked && (
              <button type="button" aria-label={`Remove ${c.code}`} onClick={() => { setDraft(rows.filter((x) => x.code !== c.code)); setMessage(null); }}
                className="grid size-7 place-items-center rounded-full text-sub hover:bg-hover"><X aria-hidden className="size-4" /></button>
            )}
          </li>
        ))}
      </ul>
      {rows.length > 0 && <p className="text-[13px] text-muted">{rows.length} {rows.length === 1 ? "course" : "courses"} · {credits} credits</p>}

      {!locked && (
        <div className="flex flex-col gap-2 rounded-xl border border-line bg-fill p-2.5">
          <label className="flex h-9 items-center gap-2 rounded-full border border-line-strong bg-surface px-3">
            <Search aria-hidden className="size-4 text-muted" />
            <input value={q} onChange={(e) => setQ(e.target.value)} autoComplete="off" aria-label="Search the course catalogue" placeholder="Add a course: code or title" className="min-w-0 flex-1 bg-transparent text-sm outline-none" />
          </label>
          {hits?.length === 0 && <p role="status" className="px-1 text-[13px] text-muted">Nothing offered this semester matches.</p>}
          {hits && (
            <ul className="grid gap-1.5">
              {hits.map((h) => (
                <li key={h.code} className="flex items-center gap-3 rounded-lg bg-surface px-3 py-2">
                  <span translate="no" className="rounded-md bg-fill px-2 py-0.5 text-xs font-bold">{h.code}</span>
                  <span className="min-w-0 flex-1">
                    <b className="block truncate text-sm">{h.title}</b>
                    {h.blocked && <span className="block text-xs font-bold text-[#a8231b]">Can’t add: {h.blocked}</span>}
                  </span>
                  <span className="text-xs text-muted">{h.credits} credits</span>
                  <Button size="sm" variant="secondary" disabled={!!h.blocked}
                    onClick={() => { setDraft([...rows, { code: h.code, title: h.title, credits: h.credits }]); setQ(""); setMessage(null); }}><Plus aria-hidden className="size-3.5" />Add</Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {message && <p role={message.ok ? "status" : "alert"} className={cn("text-sm font-bold", message.ok ? "text-[#11663a]" : "text-[#a8231b]")}>{message.text}</p>}
      <div className="flex flex-wrap items-center gap-3">
        {!onboarding && !locked && (
          <label className="flex items-center gap-2 text-sm text-sub">
            <input type="checkbox" checked={isFinal} onChange={(e) => setFinal(e.target.checked)} className="size-4 accent-[#3b63fb]" />
            These are my final courses for the semester
          </label>
        )}
        <span className="ml-auto" />
        {locked ? (
          <Button variant="secondary" onClick={() => { setFinal(false); void saveSection("courses", { finalized: false }).then(() => profile.retry()); }}>Edit courses</Button>
        ) : (
          <Button variant="accent" disabled={busy || (!onboarding && !changed && isFinal === finalSaved)} onClick={() => void save()}>
            {busy ? "Saving…" : onboarding ? "Save and continue" : "Save courses"}
          </Button>
        )}
      </div>
    </div>
  );
}
