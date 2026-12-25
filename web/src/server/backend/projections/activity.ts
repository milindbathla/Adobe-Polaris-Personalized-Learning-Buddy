/**
 * Projections over records the backend already keeps, for screens that had placeholders:
 * DASH-011 deadlines, NT01 notifications, AC02 activity history, S01 search, PROG-008 / ROAD-017 plan preview,
 * SHELL-003 the memory panel ("What Buddy knows"). Read-only except the plan commit and memory actions, which go
 * through the backend's own commands.
 */
import type { AssignmentRow } from "@/features/dashboard/types";
import { ROUTES } from "@/lib/constants";
import { catalogue } from "../catalogue";
import { BackendError, chatAgent, gateway, orchestrator } from "../client";
import { plainLines } from "./roadmap";
import { wb, type AssignmentRow as WorkbookRow } from "../workbook";

const DAY = 86_400_000;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const dayLabel = (d: Date) => `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
const sid = (s: string) => encodeURIComponent(s);
/** Newest first by instant: the services mix "+00:00" and "+05:30" times, so the text does not sort. */
const newest = (a: { at: string }, b: { at: string }) => (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0);
const readable = (s: string) => s.replace(/[._]/g, " ").toLowerCase();
/** The planner's trigger codes, as a reason a student can read. */
const TRIGGER: Record<string, string> = {
  INITIAL: "your first plan", EVIDENCE: "new quiz results", PREFERENCES_CHANGE: "a change to your preferences",
  GOAL_CHANGE: "a goal change", PROFILE_CHANGE: "a change to your academic record", CALENDAR_CHANGE: "a calendar change",
  PRIORITY_REORDER: "a change to your priorities", GOAL_PAUSED: "a paused goal", GOAL_RESUMED: "a resumed goal",
};
const why = (t: string) => TRIGGER[t.toUpperCase().replace(/[.\s]/g, "_")] ?? `a ${readable(t)}`;

/* ------------------------------------------------------------------ deadlines (DASH-011) */

interface Deadline { event_id: string; title: string; event_start: string; est_hours: number; course_code: string | null }

async function deadlines(studentId: string, now: Date, days: number) {
  const r = await gateway<{ deadlines: Deadline[] }>("GET", `/calendar/students/${sid(studentId)}/deadlines`, undefined,
    { query: { from: now.toISOString(), horizon_days: String(days) } });
  return r.deadlines.sort((a, b) => a.event_start.localeCompare(b.event_start));
}

/** Tests and assignments on the calendar in the next 30 days (the calendar's deadline horizon). */
export async function deadlineRows(studentId: string, now = new Date()): Promise<AssignmentRow[]> {
  const today = now.toDateString();
  return (await deadlines(studentId, now, 30)).map((d) => {
    const at = new Date(d.event_start);
    return {
      id: d.event_id,
      title: d.title,
      meta: `${d.course_code ? `${d.course_code} · ` : ""}due ${dayLabel(at)}${d.est_hours ? ` · about ${d.est_hours} h of prep` : ""}`,
      dueToday: at.toDateString() === today,
    };
  });
}

/** The dashboard's To do list: calendar deadlines, then the open assignments the student keeps in the workbook
 *  (a to-do typed on the dashboard is one without a due date). */
export async function todoRows(studentId: string, now = new Date()): Promise<AssignmentRow[]> {
  const [due, own] = await Promise.all([
    deadlineRows(studentId, now),
    // the calendar deadlines still show when the workbook cannot be read
    wb<{ assignments: WorkbookRow[] }>(studentId, "GET", "/assignments", undefined, { kind: "assignment", limit: 300 })
      .catch(() => ({ assignments: [] as WorkbookRow[] })),
  ]);
  const from = new Date(now).setHours(0, 0, 0, 0);
  const to = now.getTime() + 30 * DAY;
  const mine = own.assignments
    .filter((a) => (a.status === "todo" || a.status === "in_progress")
      && (!a.due_at || (Date.parse(a.due_at) >= from && Date.parse(a.due_at) <= to)))
    // dated ones by date, then the undated ones, newest at the bottom next to the input
    .sort((a, b) => (a.due_at ?? "9").localeCompare(b.due_at ?? "9") || a.created_at.localeCompare(b.created_at))
    .map((a) => ({
      id: a.assignment_id,
      title: a.title,
      meta: [a.course_code,
        a.due_at ? `due ${dayLabel(new Date(a.due_at))}` : "No due date",
        a.deliverables?.length ? `${a.deliverables.filter((d) => d.done).length} of ${a.deliverables.length} done` : null,
      ].filter(Boolean).join(" · "),
      dueToday: !!a.due_at && new Date(a.due_at).toDateString() === now.toDateString(),
      workbook: true,
    }));
  return [...due, ...mine];
}

/* ------------------------------------------------------------------ notifications (NT01, read side) */

export interface Notice { id: string; kind: "plan" | "exam" | "quiz" | "due"; at: string; title: string; detail: string; href: string }
interface PlanRow { plan_version: number; trigger: string; created_at: string }

/** Plan changes the planner committed, and tests or deadlines in the next 7 days. Newest first. */
export async function notifications(studentId: string, now = new Date()): Promise<Notice[]> {
  const [plans, soon] = await Promise.all([
    gateway<{ plans: PlanRow[] }>("GET", `/recommendation/students/${sid(studentId)}/plans`).catch(() => ({ plans: [] as PlanRow[] })),
    deadlines(studentId, now, 7).catch(() => [] as Deadline[]),
  ]);
  const out: Notice[] = plans.plans.slice(-10).map((p) => ({
    // the browser remembers dismissals by id, so the id names the student
    id: `${studentId}:plan:${p.plan_version}`, kind: "plan", at: p.created_at, title: `Your plan was updated (v${p.plan_version})`,
    detail: `After ${why(p.trigger)}.`, href: ROUTES.roadmap,
  }));
  for (const d of soon) {
    const days = Math.max(0, Math.round((new Date(d.event_start).getTime() - now.getTime()) / DAY));
    // the calendar does not say what kind of deadline it is, so the icon goes by the title
    const kind = /quiz/i.test(d.title) ? "quiz" : /exam|mid.?sem|end.?sem/i.test(d.title) ? "exam" : "due";
    out.push({ id: `${studentId}:due:${d.event_id}`, kind, at: now.toISOString(), title: `${d.title} ${days === 0 ? "today" : `in ${days} day${days === 1 ? "" : "s"}`}`,
      detail: d.course_code ? `${d.course_code} · ${dayLabel(new Date(d.event_start))}` : dayLabel(new Date(d.event_start)), href: ROUTES.timeline });
  }
  return out.sort(newest);
}

/* ------------------------------------------------------------------ activity history (AC02) */

export interface Activity { id: string; at: string; kind: "quiz" | "plan" | "study" | "chat"; title: string; detail: string; href?: string }
interface SessionRow { session_id: string; status: string; created_at: string; items_served: number }
interface HistoryEvent { event_id: string; type: string; title: string; status: string; start: string; valid_from?: string }
interface AuditRow { audit_id: string; at: string; actor: string; command: string; outcome: string; quote?: { text?: string } | null; detail?: { card_id?: string; option?: string } }

interface Turn { turn_id: string; role: string; text: string; at: string }

/** What the student has done, newest first: quizzes, plan versions, study blocks marked done, questions to Buddy. */
export async function history(studentId: string, limit = 60): Promise<Activity[]> {
  const [record, plans, cal, audit, chat, cat] = await Promise.all([
    gateway<{ sessions?: SessionRow[]; skill?: string }>("GET", `/assessment/students/${sid(studentId)}`).catch(() => ({ sessions: [] as SessionRow[] })),
    gateway<{ plans: PlanRow[] }>("GET", `/recommendation/students/${sid(studentId)}/plans`).catch(() => ({ plans: [] as PlanRow[] })),
    gateway<{ active_events?: HistoryEvent[] }>("GET", `/calendar/students/${sid(studentId)}/history`).catch(() => ({ active_events: [] as HistoryEvent[] })),
    orchestrator<AuditRow[]>("GET", `/api/students/${sid(studentId)}/audit`, undefined, { query: { limit: "50" } }).catch(() => [] as AuditRow[]),
    chatAgent<{ turns: Turn[] }>("GET", `/api/students/${sid(studentId)}/turns?limit=200`).catch(() => ({ turns: [] as Turn[] })),
    catalogue(),
  ]);
  void cat;
  const out: Activity[] = [];
  for (const s of record.sessions ?? []) {
    out.push({ id: s.session_id, at: s.created_at, kind: "quiz", title: s.status === "finished" ? "Finished a practice quiz" : "Started a practice quiz",
      detail: `${s.items_served} question${s.items_served === 1 ? "" : "s"}`, href: `${ROUTES.workbook}?tab=quizzes&open=${s.session_id}` });
  }
  for (const p of plans.plans) {
    out.push({ id: `plan:${p.plan_version}`, at: p.created_at, kind: "plan", title: `Plan v${p.plan_version}`, detail: `After ${why(p.trigger)}`, href: ROUTES.roadmap });
  }
  for (const e of cal.active_events ?? []) {
    if (e.status !== "DONE") continue;
    out.push({ id: `done:${e.event_id}`, at: e.valid_from ?? e.start, kind: "study", title: `Done: ${e.title}`, detail: readable(e.type), href: ROUTES.timeline });
  }
  // Pressing a card (Undo, Accept) writes a second row with the same quote: it is not another question. An Undo is
  // noted on the question it undid (the nearest earlier one with that quote).
  const asked = audit.filter((a) => a.actor === "STUDENT" && a.quote?.text).sort(newest);
  const undone = new Set<AuditRow>();
  asked.forEach((u, i) => {
    if (u.detail?.option !== "UNDO") return;
    const q = asked.slice(i + 1).find((a) => !a.detail?.card_id && !undone.has(a) && a.quote!.text === u.quote!.text);
    if (q) undone.add(q);
  });
  for (const a of asked) {
    if (a.detail?.card_id) continue;
    out.push({ id: a.audit_id, at: a.at, kind: "chat", title: `Asked Polaris: “${a.quote!.text!.slice(0, 80)}”`,
      detail: undone.has(a) ? `${readable(a.outcome)}, then undone` : readable(a.outcome) });
  }
  // Questions asked since the chat moved to the chat agent are in its transcript, not in the audit log. A "[card …]"
  // row is a card press, and a reply of a few characters ("B", "1", "yes") answers Polaris: neither is a question.
  for (const t of chat.turns) {
    if (t.role !== "student" || t.text.trim().length < 4 || t.text.startsWith("[card ")) continue;
    out.push({ id: t.turn_id, at: t.at, kind: "chat", title: `Asked Polaris: “${t.text.slice(0, 80)}”`, detail: "chat" });
  }
  return out.sort(newest).slice(0, limit);
}

/* ------------------------------------------------------------------ search (S01) */

export interface SearchHit { kind: string; label: string; href: string | null }
interface Match { concept_ref: string; kind: string; engine_id: string | null; label: string; score: number }

/** Courses, goals, careers and skills that match the text (the knowledge base's own matcher). */
export async function search(q: string): Promise<SearchHit[]> {
  const text = q.trim().slice(0, 200);
  if (text.length < 2) return [];
  const rows = await orchestrator<Match[]>("GET", "/api/onboarding/similarity", undefined,
    { query: { q: text, kinds: "course,goal,track,career,skill", top_n: "10" } });
  return rows.map((r) => ({
    kind: r.kind,
    label: r.label,
    href: r.kind === "course" && r.engine_id ? ROUTES.course(r.engine_id) : r.kind === "goal" || r.kind === "track" ? ROUTES.roadmap : null,
  }));
}

/* ------------------------------------------------------------------ plan preview (PROG-008, ROAD-017) */

interface Diff {
  courses_added?: unknown[]; courses_removed?: unknown[]; courses_moved?: unknown[];
  blocks_created?: unknown[]; blocks_moved?: unknown[]; blocks_cancelled?: unknown[]; explanations?: string[];
}
interface Replan { committed?: boolean; plan_version?: number; validation_ok?: boolean; rule_warnings?: { message?: string }[]; diff?: Diff }

/** Re-run the planner on the current profile and signals: a dry run shows what would change; apply commits it. */
export async function planPreview(studentId: string, apply: boolean) {
  const r = await gateway<Replan>("POST", `/recommendation/students/${sid(studentId)}/replan`,
    { event: "profile.changed", dry_run: !apply, include_plan: false });
  const d = r.diff ?? {};
  const n = (x?: unknown[]) => x?.length ?? 0;
  const cat = await catalogue();
  return {
    applied: apply && !!r.committed,
    version: r.plan_version ?? null,
    valid: r.validation_ok !== false,
    changes: plainLines(cat, d.explanations ?? []),
    counts: {
      coursesAdded: n(d.courses_added), coursesRemoved: n(d.courses_removed), coursesMoved: n(d.courses_moved),
      blocksCreated: n(d.blocks_created), blocksMoved: n(d.blocks_moved), blocksCancelled: n(d.blocks_cancelled),
    },
    warnings: plainLines(cat, (r.rule_warnings ?? []).map((w) => w.message ?? "").filter(Boolean)),
  };
}

/* ------------------------------------------------------------------ memory panel (SHELL-003) */

export interface MemoryItem { ref: string; group: string; text: string; quote: string | null; saidOn: string | null; status: string; certainty: string | null; actions: string[] }
interface PanelItem { ref: string; group: string; text: string; quote: string | null; said_on: string | null; status_chip: string; certainty_word: string | null; actions: string[] }

export async function memory(studentId: string): Promise<MemoryItem[]> {
  const r = await orchestrator<{ items: PanelItem[] }>("GET", `/api/students/${sid(studentId)}/memory`);
  return r.items.map((i) => ({ ref: i.ref, group: i.group, text: i.text, quote: i.quote, saidOn: i.said_on, status: i.status_chip,
    certainty: i.certainty_word, actions: i.actions }));
}

/** Only the actions an item offers itself, and never FORGET_ALL from here (it needs a typed confirmation). */
const ALLOWED = new Set(["CONFIRM", "NOT_TRUE", "DELETE", "RECHECK", "EDIT", "DISPUTE"]);

export async function memoryAction(studentId: string, action: string, ref: string, newValue?: string) {
  if (!ALLOWED.has(action)) throw new BackendError(422, "INVALID_ARGUMENTS", "That action isn't available here.");
  const items = await memory(studentId);
  const item = items.find((i) => i.ref === ref);
  if (!item || !item.actions.includes(action)) throw new BackendError(404, "NOT_FOUND", "That item can't be changed that way.");
  if (action === "EDIT" && !newValue?.trim()) throw new BackendError(422, "INVALID_ARGUMENTS", "Type the corrected text.");
  const reply = await orchestrator<{ text?: string }>("POST", `/api/students/${sid(studentId)}/memory/action`,
    { session_id: "s_web_panel", action, target_ref: ref, ...(action === "EDIT" ? { new_value: newValue!.trim().slice(0, 500) } : {}) });
  return { text: reply.text ?? "Done." };
}
