"use client";

import { Bell, CalendarCheck, ChevronLeft, CircleHelp, Clock, FileText, History, RotateCcw, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";

/** NT01 (read side): plan changes and tests due soon, from /api/notifications. */
export interface Notice { id: string; kind: "plan" | "exam" | "quiz" | "due"; at: string; title: string; detail: string; href: string }

/** The backend keeps no read state, so what was dismissed or snoozed is remembered in this browser only. */
const KEY = "notifications:put-away";
const CHANGED = "notifications:changed";
const SNOOZE = 60 * 60_000;

/** When a notice was put away; `until` is set when it was snoozed and comes back. */
type PutAway = Record<string, { at: number; until?: number }>;

function load(): PutAway {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? "{}") as PutAway;
  } catch {
    return {};
  }
}

function save(next: PutAway) {
  try {
    localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(Object.entries(next).sort((a, b) => b[1].at - a[1].at).slice(0, 300))));
  } catch {
    // storage blocked: the notice just stays
  }
  window.dispatchEvent(new Event(CHANGED));
}

/** The notices showing now, the ones put away (newest first), and the actions on them. */
function useNotifications() {
  const state = useApi<Notice[]>("/api/notifications");
  const [store, setStore] = useState<{ away: PutAway; now: number }>({ away: {}, now: 0 });
  useEffect(() => {
    const read = () => setStore({ away: load(), now: Date.now() });
    read();
    window.addEventListener(CHANGED, read);
    const tick = setInterval(read, 30_000); // a snoozed notice comes back on its own
    return () => { window.removeEventListener(CHANGED, read); clearInterval(tick); };
  }, []);
  const { away, now } = store;
  // Several class edits in a row each make a plan version: the same notice on the same day is shown once.
  const list = state.data?.filter((n, i, all) => all.findIndex((x) => x.title.replace(/\(v\d+\)/, "") === n.title.replace(/\(v\d+\)/, "") && x.detail === n.detail && x.at.slice(0, 10) === n.at.slice(0, 10)) === i);
  const isAway = (n: Notice) => !!away[n.id] && !(away[n.id].until! <= now);
  const active = list?.filter((n) => !isAway(n));
  const past = (list ?? []).filter(isAway).sort((a, b) => away[b.id].at - away[a.id].at);
  const dismiss = (ids: string[]) => save({ ...load(), ...Object.fromEntries(ids.map((id) => [id, { at: Date.now() }])) });
  const snooze = (id: string) => save({ ...load(), [id]: { at: Date.now(), until: Date.now() + SNOOZE } });
  const restore = (id: string) => {
    const next = load();
    delete next[id];
    save(next);
  };
  return { state, active, past, away, now, dismiss, snooze, restore };
}

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });

function ago(then: number, now: number) {
  const min = Math.max(0, Math.floor((now - then) / 60_000));
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  if (min < 24 * 60) return `${Math.floor(min / 60)} h ago`;
  const days = Math.floor(min / (24 * 60));
  return days === 1 ? "yesterday" : days < 7 ? `${days} days ago` : day.format(then);
}
// `now` is read every 30 s, so a snooze just made still counts as the full hour
const remind = (left: number) => left >= SNOOZE - 60_000 ? "Reminding you in 1 hour" : `Reminding you in ${Math.max(1, Math.ceil(left / 60_000))} min`;
const capital =(s: string) => s.charAt(0).toUpperCase() + s.slice(1);

const ICON = {
  due: [FileText, "bg-violet-soft text-accent"],
  quiz: [CircleHelp, "bg-orange-soft text-orange-ink"],
  exam: [CalendarCheck, "bg-red-soft text-red"],
} as const;

function Mark({ kind }: { kind: Notice["kind"] }) {
  if (kind === "plan") return <BuddyMark size={38} className="size-[38px]" />;
  const [Icon, tone] = ICON[kind];
  return <span className={cn("grid size-[38px] shrink-0 place-items-center rounded-full", tone)}><Icon aria-hidden className="size-[18px]" /></span>;
}

const SMALL = "grid size-[30px] shrink-0 place-items-center rounded-full border border-line bg-surface text-sub hover:bg-fill hover:text-ink";

function Card({ notice, meta, onOpen, children }: { notice: Notice; meta: string | null; onOpen: () => void; children: React.ReactNode }) {
  return (
    <li className="relative flex gap-3 rounded-2xl border border-line bg-surface p-3 hover:border-line-strong">
      <Mark kind={notice.kind} />
      <div className="min-w-0 flex-1">
        {/* the link covers the whole card; the buttons sit above it */}
        <Link href={notice.href} onClick={onOpen} className="block text-sm leading-snug font-bold text-ink after:absolute after:inset-0 after:rounded-2xl">{notice.title}</Link>
        <p className="mt-1 text-[13px] leading-snug text-sub">{notice.detail}</p>
        {meta && <p className="mt-2 text-xs text-muted">{meta}</p>}
      </div>
      <div className="relative flex gap-1.5 self-start">{children}</div>
    </li>
  );
}

function Panel({ onClose }: { onClose: () => void }) {
  const { state, active, past, away, now, dismiss, snooze, restore } = useNotifications();
  const [history, setHistory] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => ref.current?.focus(), []);
  // The pressed button leaves the list, so the focus is kept on the panel.
  const act = (run: () => void) => () => { run(); ref.current?.focus(); };
  const shown = history ? past : active;

  return (
    <div ref={ref} role="dialog" aria-label="Notifications" tabIndex={-1}
      className="fixed top-[60px] right-3 z-50 flex max-h-[calc(100dvh-76px)] w-[min(400px,calc(100vw-24px))] flex-col rounded-[20px] border border-line bg-page shadow-[0_18px_48px_rgb(0_0_0/0.16)] outline-none sm:right-5">
      <div className="flex items-center gap-2 p-4 pb-3">
        {history && <button type="button" aria-label="Back to notifications" onClick={act(() => setHistory(false))} className={SMALL}><ChevronLeft aria-hidden className="size-4" /></button>}
        <h2 className="text-lg font-bold text-ink">{history ? "History" : "Notifications"}</h2>
        {!history && !!active?.length && <span className="grid h-5 min-w-5 place-items-center rounded-full bg-accent px-1.5 text-xs font-bold text-white">{active.length}</span>}
        {!history && (
          <div className="ml-auto flex gap-2">
            {!!active?.length && (
              <button type="button" onClick={act(() => dismiss(active.map((n) => n.id)))}
                className="h-[30px] rounded-full border border-line bg-surface px-3 text-[13px] font-bold text-ink hover:bg-fill">Dismiss all</button>
            )}
            <button type="button" aria-label="History" onClick={act(() => setHistory(true))} className={SMALL}><History aria-hidden className="size-4" /></button>
          </div>
        )}
      </div>
      <div className="min-h-0 overflow-y-auto overscroll-contain px-4 pb-4">
        {state.error ? <ErrorState message={state.error} onRetry={state.retry} />
          : !shown || !now ? <LoadingState label="Loading notifications" />
          : !shown.length ? (
            <div className="grid justify-items-center gap-2 px-4 py-10 text-center">
              {history ? <History aria-hidden className="size-5 text-sub" /> : <Bell aria-hidden className="size-5 text-sub" />}
              <b className="text-sm text-ink">{history ? "Nothing in history" : "You are all caught up"}</b>
              <p className="text-[13px] text-muted">{history ? "Dismissed and snoozed notifications show here." : "Nothing new right now."}</p>
            </div>
          ) : (
            <ul className="grid gap-2.5">
              {shown.map((n) => {
                const put = away[n.id];
                // A due item has no time of its own: its date is already in the detail.
                const meta = !history ? (n.kind === "plan" ? capital(ago(Date.parse(n.at), now)) : null)
                  : put.until ? remind(put.until - now) : `Dismissed ${ago(put.at, now)}`;
                return (
                  <Card key={n.id} notice={n} meta={meta} onOpen={onClose}>
                    {history ? (
                      <button type="button" aria-label={`Restore: ${n.title}`} title="Restore" onClick={act(() => restore(n.id))} className={SMALL}><RotateCcw aria-hidden className="size-3.5" /></button>
                    ) : (
                      <>
                        <button type="button" aria-label={`Remind me in 1 hour: ${n.title}`} title="Remind me in 1 hour" onClick={act(() => snooze(n.id))} className={SMALL}><Clock aria-hidden className="size-3.5" /></button>
                        <button type="button" aria-label={`Dismiss: ${n.title}`} title="Dismiss" onClick={act(() => dismiss([n.id]))} className={SMALL}><X aria-hidden className="size-3.5" /></button>
                      </>
                    )}
                  </Card>
                );
              })}
            </ul>
          )}
      </div>
    </div>
  );
}

/** The top bar's bell and its panel. Closes on Escape or a click outside. */
export function NotificationsBell({ className }: { className: string }) {
  const count = useNotifications().active?.length ?? 0;
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const bell = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); bell.current?.focus(); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  return (
    <div ref={box}>
      <button ref={bell} type="button" aria-label={count ? `Notifications, ${count} new` : "Notifications"} aria-expanded={open} aria-haspopup="dialog"
        onClick={() => setOpen(!open)} className={className}>
        <Bell aria-hidden className="size-[20px]" />
        {count > 0 && <span aria-hidden className="absolute top-2 right-2.5 size-2 rounded-full bg-accent ring-2 ring-fill" />}
      </button>
      {open && <Panel onClose={() => setOpen(false)} />}
    </div>
  );
}
