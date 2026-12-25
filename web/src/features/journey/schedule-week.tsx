"use client";

/* "Schedule my week": the student picks the half-hour blocks they can study, those are saved as their study windows, and
 * only then is the week built from the plan (replan schedule.requested). The picker is the one the Add-a-goal wizard
 * used to have. */

import { useRouter } from "next/navigation";
import { type KeyboardEvent, useEffect, useRef, useState } from "react";
import { OnboardingFrame, Question } from "@/features/onboarding/welcome/frame";
import "@/features/goals/add-goal.css";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";

const toggle = <T,>(list: T[], item: T) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

/** Booked half-hour blocks as the planner's study windows: one per time range, with its days (0 = Monday). */
function windows(booked: number[]) {
  const time = (half: number) => (half >= 48 ? "23:59" : `${String(Math.floor(half / 2)).padStart(2, "0")}:${half % 2 ? "30" : "00"}`);
  const ranges = new Map<string, number[]>();
  for (let day = 0; day < 7; day++) {
    for (let half = 0; half < 48; half++) {
      if (!booked.includes(day * 48 + half)) continue;
      let end = half + 1;
      while (end < 48 && booked.includes(day * 48 + end)) end++;
      const key = `${time(half)}-${time(end)}`;
      ranges.set(key, [...(ranges.get(key) ?? []), day]);
      half = end;
    }
  }
  return [...ranges].map(([key, days]) => ({ days, start: key.split("-")[0], end: key.split("-")[1] }));
}

/** A half-hour block is `day * 48 + half hour`. */
const blocks = (days: number[], from: number, to: number) =>
  days.flatMap((d) => Array.from({ length: to - from }, (_, i) => d * 48 + from + i));

const clock = (half: number) => `${Math.floor(half / 2) % 12 || 12}:${half % 2 ? "30" : "00"} ${half < 24 ? "AM" : "PM"}`;
const duration = (count: number) => {
  const h = Math.floor(count / 2);
  return h === 0 ? `${count * 30} min` : count % 2 ? `${h} h 30 min` : `${h} h`;
};

function Next({ onClick, disabled, children }: { onClick: () => void; disabled?: boolean; children: string }) {
  return (
    <button type="button" className="obwf-cta obwf-primary" onClick={onClick} disabled={disabled}>
      {children} <span aria-hidden="true">→</span>
    </button>
  );
}

function Week({ booked, setBooked, onBack, onDone, busy, error, label, built, onNext }: {
  booked: number[]; setBooked: (b: number[]) => void; onBack: () => void; onDone: () => void;
  busy: boolean; error: string; label: string; built?: string; onNext: () => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  // one tab stop for the whole grid; the arrow keys move inside it
  const [cursor, setCursor] = useState(16);
  useEffect(() => {
    const row = scroller.current?.querySelector<HTMLElement>('[data-block="16"]');
    if (row && scroller.current) scroller.current.scrollTop = row.offsetTop - 4;
  }, []);

  const move = (e: KeyboardEvent) => {
    const day = Math.floor(cursor / 48);
    const half = cursor % 48;
    const to = {
      ArrowUp: [day, half - 1], ArrowDown: [day, half + 1], ArrowLeft: [day - 1, half], ArrowRight: [day + 1, half],
    }[e.key];
    if (!to) return;
    e.preventDefault();
    const next = Math.min(6, Math.max(0, to[0])) * 48 + Math.min(47, Math.max(0, to[1]));
    setCursor(next);
    scroller.current?.querySelector<HTMLElement>(`[data-block="${next}"]`)?.focus();
  };

  const add = (more: number[]) => setBooked([...new Set([...booked, ...more])]);

  return (
    <>
      <div className="ag-head ag-headRow">
        <Question>When can you study each week?</Question>
        <p>Each block is 30 minutes. Pick the blocks you can study. Polaris books them in advance so the plan can suggest content for each one.</p>
      </div>
      <div className="ag-planner">
        <div className="ag-grid">
          <div className="ag-gridRow ag-days">
            <span />
            {DAYS.map((day, d) => {
              const count = booked.filter((b) => Math.floor(b / 48) === d).length;
              return <div key={day}><b>{day.slice(0, 3)}</b><span>{count ? duration(count) : "·"}</span></div>;
            })}
          </div>
          <div className="ag-scroll" ref={scroller} role="group" aria-label="Study blocks. Use the arrow keys to move, space to pick." onKeyDown={move}>
            {Array.from({ length: 48 }, (_, half) => (
              <div key={half} className="ag-gridRow" data-hour={half % 2 === 0}>
                <span aria-hidden="true">{half % 2 === 0 ? `${(half / 2) % 12 || 12} ${half < 24 ? "AM" : "PM"}` : ""}</span>
                {DAYS.map((day, d) => {
                  const id = d * 48 + half;
                  return (
                    <button
                      key={day} type="button" data-block={id} tabIndex={id === cursor ? 0 : -1}
                      aria-label={`${day} ${clock(half)}`} aria-pressed={booked.includes(id)}
                      onFocus={() => setCursor(id)} onClick={() => setBooked(toggle(booked, id))}
                    />
                  );
                })}
              </div>
            ))}
          </div>
        </div>
        <aside aria-label="Your week">
          <div className="ag-total">
            <span className="ag-legend">Booked this week</span>
            <b>{booked.length ? duration(booked.length) : "0 h"}</b>
            <p role="status">{booked.length ? "These blocks are your study hours each week." : "Pick the blocks you can study."}</p>
          </div>
          <span className="ag-legend">Quick fill</span>
          <div className="ag-quick">
            <button type="button" onClick={() => add(blocks([0, 1, 2, 3, 4], 36, 42))}>Weekday evenings</button>
            <button type="button" onClick={() => add(blocks([5, 6], 16, 24))}>Weekend mornings</button>
            <button type="button" onClick={() => setBooked([])}>Clear all</button>
          </div>
          <p className="ag-key"><i aria-hidden="true" />Study block<i aria-hidden="true" />Free</p>
        </aside>
      </div>
      {error && <p className="ag-hint" role="alert">{error}</p>}
      <div className="ag-actions">
        {built ? <p className="ag-note" role="status">{built}</p> : <button type="button" className="obwf-skip" onClick={onBack}>Back</button>}
        {built ? <Next onClick={onNext}>Continue</Next>
          : <Next onClick={onDone} disabled={busy || !booked.length}>{busy ? "Building your week…" : label}</Next>}
      </div>
    </>
  );
}

/** Study windows (days 0 = Monday, "HH:MM") back to booked half-hour blocks. */
function fromWindows(list: { days: number[]; start: string; end: string }[]) {
  const half = (t: string) => { const [h, m] = t.split(":").map(Number); return h * 2 + (m >= 30 ? 1 : 0); };
  return list.flatMap((w) => w.days.flatMap((d) => Array.from({ length: Math.max(0, half(w.end) - half(w.start)) }, (_, i) => d * 48 + half(w.start) + i)));
}

/** The free-slot picker, opened on the student's saved slots, and the button that builds the week from them. With
 *  `note` it shows that text once built and waits for Continue; without, `onBuilt` runs straight after the build. */
export function SchedulePicker({ label, note, onBack, onBuilt }: { label: string; note?: string; onBack: () => void; onBuilt: () => void }) {
  const [booked, setBooked] = useState<number[]>([]);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [built, setBuilt] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    void api<{ windows: { days: number[]; start: string; end: string }[] }>("/api/schedule")
      .then((p) => { setBooked([...new Set(fromWindows(p.windows))]); })
      .catch(() => undefined)
      .finally(() => setReady(true));
  }, []);

  async function build() {
    setBusy(true);
    setError("");
    try {
      await api("/api/schedule", { method: "POST", body: JSON.stringify({ windows: windows(booked) }) });
      window.dispatchEvent(new Event("buddy:changed"));
      if (note) setBuilt(true); else onBuilt();
    } catch (e) {
      setError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t build your week. Check your connection and try again.");
    }
    setBusy(false);
  }

  return ready
    ? <Week booked={booked} setBooked={setBooked} onBack={onBack} onDone={build} busy={busy} error={error} label={label} built={built ? note : undefined} onNext={onBuilt} />
    : <Question>Loading your week…</Question>;
}

export function ScheduleWeek() {
  const router = useRouter();
  return (
    <OnboardingFrame num="01" name="Schedule my week" offset={8} back={[]} cardClassName="ag-card ag-week">
      <SchedulePicker label="Build my week" onBack={() => router.back()} onBuilt={() => router.push(ROUTES.timeline)} />
    </OnboardingFrame>
  );
}
