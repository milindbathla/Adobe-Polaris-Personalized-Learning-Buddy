"use client";

import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { trap } from "@/components/ui/drawer";
import { notify } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";
import { InlineAlert } from "@/components/ui/alert";

const FIELD = "h-10 w-full rounded-lg border border-line bg-surface px-3 text-sm";
/** The add dialog's inputs and labels, per the design board. */
const DIALOG_FIELD = "h-11 w-full rounded-xl border-[1.5px] border-line-strong bg-surface px-3.5 text-[15px] font-normal tracking-normal text-ink normal-case focus-visible:border-accent focus-visible:ring-2 focus-visible:ring-accent";
const DIALOG_LABEL = "grid gap-1.5 text-xs font-bold tracking-[0.04em] text-muted uppercase";
const pad = (n: number) => String(n).padStart(2, "0");
const dateInput = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const timeInput = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;

/** Local date + time inputs to an ISO instant with zone (the calendar refuses naive times). */
const instant = (date: string, time: string) => new Date(`${date}T${time}`).toISOString();

/** Date, start and end inputs shared by "Add to timeline" and "Move dates". */
function When({ start, end, field = FIELD, label = "grid gap-1 text-xs font-bold text-muted", gap = "gap-2" }: { start: Date; end: Date; field?: string; label?: string; gap?: string }) {
  return (
    <div className={`grid grid-cols-3 ${gap}`}>
      <label className={label}>Date
        <input name="date" type="date" required defaultValue={dateInput(start)} className={field} /></label>
      <label className={label}>Starts
        <input name="start" type="time" required defaultValue={timeInput(start)} className={field} /></label>
      <label className={label}>Ends
        <input name="end" type="time" required defaultValue={timeInput(end)} className={field} /></label>
    </div>
  );
}

function span(form: FormData) {
  const date = String(form.get("date"));
  return { start: instant(date, String(form.get("start"))), end: instant(date, String(form.get("end"))) };
}

const message = (e: unknown) => (e instanceof ApiError ? e.detail || e.message : "Couldn't reach the calendar.");

export interface Written { replan?: { committed: boolean | null; pending?: boolean } | null }

/** Says what a saved calendar change did to the plan, then reloads: later when Buddy is still replanning, because a
 *  read made now would only wait for it and fail. */
export function afterWrite(done: string, r: Written, reload: () => void) {
  if (r.replan?.pending) {
    notify(`${done} Polaris is still replanning your study time. Refresh in a minute to see it.`);
    setTimeout(reload, 60_000);
    return;
  }
  notify(r.replan?.committed === false ? `${done} It’s saved on your calendar, but Polaris couldn’t update the plan around it.` : done);
  reload();
}

/** TL03: add the student's own event. */
export function AddEventDialog({ onDone, onCancel }: { onDone: (r: Written) => void; onCancel: () => void }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const start = new Date();
  start.setHours(start.getHours() + 1, 0, 0, 0);
  const end = new Date(start.getTime() + 3_600_000);

  // As the side drawers: once something is typed, the dimmed page does nothing and Esc asks for a second press.
  const typed = useRef(false);
  const [warned, setWarned] = useState(false);
  const [opener] = useState(() => (typeof document === "undefined" ? null : (document.activeElement as HTMLElement | null)));
  useEffect(() => () => opener?.focus(), [opener]);
  function escape() {
    if (pending) return;
    if (typed.current && !warned) return setWarned(true);
    onCancel();
  }

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setPending(true);
    setError(null);
    try {
      const r = await api<Written>("/api/timeline/events", {
        method: "POST",
        body: JSON.stringify({ title: String(form.get("title")), kind: String(form.get("kind")), ...span(form) }),
      });
      onDone(r);
    } catch (err) {
      setError(message(err));
    } finally {
      setPending(false);
    }
  }

  return (
    <dialog ref={(el) => { if (el && !el.open) el.showModal(); }} aria-labelledby="add-title"
      onCancel={(e) => { e.preventDefault(); escape(); }}
      onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); escape(); } else trap(e); }}
      onInput={() => { typed.current = true; setWarned(false); }}
      onClick={(e) => { if (e.target === e.currentTarget && !pending && !typed.current) onCancel(); }}
      className="m-auto w-[min(680px,calc(100vw-32px))] rounded-[20px] bg-surface p-0 text-text shadow-[0_24px_64px_rgba(0,0,0,0.28)] backdrop:bg-ink/45">
      <form onSubmit={submit} className="grid">
        <div className="flex items-start gap-3 px-7 pt-6 pb-2">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <h2 id="add-title" className="text-[22px] font-extrabold tracking-[-0.01em] text-ink">Add to timeline</h2>
            <p className="text-sm text-muted">Polaris plans study time around it.</p>
          </div>
          <button type="button" aria-label="Close" onClick={onCancel} disabled={pending}
            className="grid size-[34px] shrink-0 place-items-center rounded-full border border-line-strong text-sub hover:bg-fill">
            <X className="size-3.5" strokeWidth={2} />
          </button>
        </div>
        <div className="grid gap-[18px] px-7 pt-3 pb-2">
          <label className={DIALOG_LABEL}>Title
            <input name="title" required maxLength={120} autoComplete="off" className={DIALOG_FIELD} /></label>
          <label className={DIALOG_LABEL}>Kind
            <select name="kind" defaultValue="career" className={DIALOG_FIELD}>
              <option value="career">Career (interview, application, internship)</option>
              <option value="campus">Campus (club, workshop, talk)</option>
              <option value="personal">Personal</option>
            </select></label>
          <When start={start} end={end} field={DIALOG_FIELD} label={DIALOG_LABEL} gap="gap-3.5" />
          {error && <InlineAlert tone="error">{error}</InlineAlert>}
          {warned && <p role="status" className="text-sm text-muted">Press Esc again to close and discard what you typed.</p>}
          {pending && <p role="status" className="text-sm text-muted">Saving, then replanning your study time. This can take up to two minutes.</p>}
        </div>
        <div className="flex items-center justify-between gap-2.5 px-7 pt-4 pb-6">
          <Button type="button" variant="secondary" onClick={onCancel} disabled={pending}>Cancel</Button>
          <Button variant="accent" type="submit" disabled={pending} className="px-5">{pending ? "Adding…" : "Add to timeline"}</Button>
        </div>
      </form>
    </dialog>
  );
}

/** TL04: move a one-off event or study block (a moved study block is pinned by the planner). */
export function MoveEventForm({ eventId, version, start, end, onDone, onCancel }: {
  /** Omitted: the adapter checks against the calendar's current version. */
  eventId: string; version?: number; start: Date; end: Date; onDone: (r: Written) => void; onCancel: () => void;
}) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setPending(true);
    setError(null);
    try {
      const r = await api<Written>(`/api/timeline/events/${encodeURIComponent(eventId)}`, {
        method: "PATCH", body: JSON.stringify({ action: "move", version, ...span(new FormData(e.currentTarget)) }),
      });
      onDone(r);
    } catch (err) {
      setError(message(err));
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-3 rounded-xl bg-fill p-3.5">
      <h3 className="text-sm font-bold">Move to</h3>
      <When start={start} end={end} />
      {pending && <p role="status" className="text-xs text-muted">Saving, then replanning your study time. This can take up to two minutes.</p>}
      {error && <InlineAlert tone="error">{error}</InlineAlert>}
      <div className="flex justify-end gap-2">
        <Button type="button" size="sm" variant="secondary" onClick={onCancel} disabled={pending}>Cancel</Button>
        <Button variant="accent" type="submit" size="sm" disabled={pending}>{pending ? "Moving…" : "Move"}</Button>
      </div>
    </form>
  );
}
