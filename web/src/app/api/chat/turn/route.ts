import { toChat, SCREENS, sessionIdOk, type Reply, type Screen } from "@/server/backend/chat";
import { BackendError, chatAgent } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

/** How much of an attached file goes with the turn: enough for a few pages, small enough for the model's context. */
const ATTACH_CHARS = 12_000;

/** CHAT-003: an attached file goes to the chat agent as a pasted block (it treats it as data, never instructions).
 *  A PDF was first stored as a note (/api/workbook/documents), so its text is read back from the student's own note. */
async function attachedBlocks(sid: string, a: unknown) {
  if (!a || typeof a !== "object") return [];
  const { noteId, text } = a as { noteId?: unknown; text?: unknown };
  let body = "";
  if (noteId !== undefined) {
    body = (await wb<{ note: { body?: string } }>(sid, "GET", `/notes/${id(noteId, "noteId")}`)).note.body ?? "";
  } else if (typeof text === "string") {
    body = text;
  }
  body = body.trim().slice(0, ATTACH_CHARS);
  return body ? [{ block_id: `upload_${Date.now().toString(36)}`, source: "UPLOAD", text: body }] : [];
}

const SCOPE_KINDS = ["Skill", "Course", "Topic", "Block", "Resource", "Semester", "Goal", "Other"];
const cut = (v: unknown, n: number) => (typeof v === "string" && v.trim() ? v.trim().slice(0, n) : null);
const cutList = (v: unknown, k: number, n: number) => (Array.isArray(v) ? v.map((x) => cut(x, n)).filter((x): x is string => !!x).slice(0, k) : []);

/** The plan item a scoped "Tweak with Buddy" box is about; trimmed to the orchestrator's limits (UIScope). */
function scopeOf(v: unknown) {
  if (!v || typeof v !== "object") return null;
  const s = v as Record<string, unknown>;
  const title = cut(s.title, 200);
  if (!title) return null;
  const code = cut(s.courseCode, 12);
  return {
    kind: SCOPE_KINDS.includes(s.kind as string) ? s.kind : "Other", title, ref: cut(s.ref, 200),
    course_code: code && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(code) ? code : null, skill_id: cut(s.skillId, 80),
    event_id: cut(s.eventId, 120), start: cut(s.start, 40), end: cut(s.end, 40),
    parents: cutList(s.parents, 4, 200), resources: cutList(s.resources, 8, 200),
  };
}

function focusTimerOf(v: unknown) {
  if (!v || typeof v !== "object") return null;
  const t = v as Record<string, unknown>;
  const mode = ["stopwatch", "countdown", "pomodoro"].includes(t.mode as string) ? t.mode : null;
  const status = ["idle", "running", "paused"].includes(t.status as string) ? t.status : null;
  const phase = ["focus", "break", "long"].includes(t.phase as string) ? t.phase : null;
  if (!mode || !status || !phase) return null;
  const num = (x: unknown) => (typeof x === "number" && Number.isFinite(x) ? Math.round(x) : null);
  const p = t.pomodoro && typeof t.pomodoro === "object" ? (t.pomodoro as Record<string, unknown>) : null;
  return {
    mode, status, phase, round: num(t.round) ?? 1,
    remaining_seconds: num(t.remaining_seconds), elapsed_seconds: num(t.elapsed_seconds),
    countdown: num(t.countdown),
    pomodoro: p ? { focus: num(p.focus), short: num(p.short), long: num(p.long) } : null,
    sound: typeof t.sound === "boolean" ? t.sound : false,
  };
}

/** C01: one chat turn. The chat agent (chat_agent_plan.md) answers, and proposes changes as confirmation cards. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    if (!sessionIdOk(b.sessionId)) throw new BackendError(422, "INVALID_ARGUMENTS", "sessionId is invalid");
    const screen: Screen = SCREENS.includes(b.screen as Screen) ? (b.screen as Screen) : "CHAT";
    const reply = await chatAgent<Reply>("POST", "/api/turn", {
      student_id: sid, session_id: b.sessionId, text: str(b.text, "text", 4000),
      pasted_blocks: await attachedBlocks(sid, b.attachment),
      ui_context: { screen, selected_ref: typeof b.selectedRef === "string" ? b.selectedRef.slice(0, 200) : null,
        scope: scopeOf(b.scope), focus_timer: focusTimerOf(b.focusTimer) },
      ...(typeof b.clientMessageId === "string" && /^m_[a-z0-9]{6,40}$/.test(b.clientMessageId) ? { msg_id: b.clientMessageId } : {}),
    }, { timeoutMs: 240_000 });  // a planning turn runs ~9 model rounds (one took 193 s); CHAT_LLM_TIMEOUT_S caps each
    return toChat(reply);
  });
}
