// The port for re-processing: every saved edit is announced here as one change. If REPROCESS_URL is set the buddy
// receives it; until then a built-in handler does what the app allows today. See README.md#change-protocol.
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { callApp, planProblem } from "./app.mjs";

const STATUSES = ["done", "plan_rejected", "restart_needed", "pending", "failed"];
const LOCAL = ["localhost", "127.0.0.1", "[::1]"];
// Kept in a file, not a table: the database's structure is not ours to change.
const file = () => process.env.CHANGES_FILE || fileURLToPath(new URL(".data/changes.jsonl", import.meta.url));

/** `changed` maps a field to [old, new]. `applied` is set when the app already replanned while saving. */
export function makeChange({ type, student = null, table, key, changed, affected = student ? [student] : [], applied }) {
  const done = applied === undefined ? null : entry(student, applied);
  return {
    event_id: `evt_${crypto.randomUUID().replaceAll("-", "").slice(0, 16)}`,
    event_type: type,
    student_id: student,
    source: "db-viewer",
    occurred_at: new Date().toISOString(),
    payload: { table, key, changed, affected_students: affected, already_replanned: applied !== undefined,
      replanned: done && { status: done.status, detail: done.detail, plan_version: done.plan_version } },
  };
}

const entry = (student_id, result) => {
  const plan = result?.replan ?? result;
  const problem = planProblem(result);
  return { student_id, status: problem ? "plan_rejected" : "done", plan_version: plan?.plan_version, detail: problem };
};

// The overall status is the worst one among the students.
function combine(students) {
  const status = ["pending", "failed", "plan_rejected"].find((s) => students.some((x) => x.status === s)) ?? "done";
  return { status, detail: students.find((x) => x.status === status)?.detail ?? "", students };
}

async function replan(students, event) {
  const results = [];
  for (const student of students) {
    try {
      results.push(entry(student, await callApp("recommendation.replan", { student_id: student, event })));
    } catch (error) {
      results.push({ student_id: student, status: error.unreachable ? "pending" : "failed", detail: error.message });
    }
  }
  return combine(results);
}

async function builtIn(change, applied, again) {
  const students = change.payload.affected_students;
  if (change.event_type === "kb.rebuilt") {
    // The planner, the assessment engine and the chat re-read the course catalogue when its fingerprint changes
    // (PgStore.load_kb, AssessmentService, Engines.kb; D98), so the affected students are planned at once.
    if (!students.length) return { status: "done", detail: "No student is affected.", students: [] };
    return replan(students, "profile.changed");
  }
  if (applied !== undefined) return combine([entry(change.student_id, applied)]);
  return replan(students, change.event_type);
}

async function send(change, address) {
  let url;
  try {
    url = new URL(address);
  } catch {
    url = null;
  }
  if (!url || !LOCAL.includes(url.hostname)) return { status: "failed", detail: "REPROCESS_URL must be a local address; nothing was sent.", students: [] };
  try {
    const response = await fetch(url, { method: "POST", redirect: "error", signal: AbortSignal.timeout(Number(process.env.REPROCESS_TIMEOUT_MS) || 120000),
      headers: { "content-type": "application/json", "x-api-key": process.env.REPROCESS_KEY ?? process.env.AGENT_API_KEY ?? "" }, body: JSON.stringify(change) });
    const reply = await response.json().catch(() => ({}));
    if (!response.ok || !STATUSES.includes(reply.status)) throw new Error(`it answered ${response.status} without a status`);
    return { status: reply.status, detail: String(reply.detail ?? ""), students: Array.isArray(reply.students) ? reply.students : [] };
  } catch (error) {
    return { status: "pending", detail: `The buddy did not take the change: ${error.message}`, students: [] };
  }
}

async function deliver(change, applied, again) {
  const reply = process.env.REPROCESS_URL ? await send(change, process.env.REPROCESS_URL) : await builtIn(change, applied, again);
  try {
    fs.mkdirSync(path.dirname(file()), { recursive: true });
    fs.appendFileSync(file(), `${JSON.stringify({ at: new Date().toISOString(), change, reply })}\n`);
  } catch (error) {
    // The edit is already saved; failing to note it must not look like a failed edit.
    console.error(`change ${change.event_id} was not recorded: ${error.message}`);
  }
  return reply;
}

/** Announces one saved edit. */
export const announce = (change, applied) => deliver(change, applied, false);

/** Every change, newest first, with its latest reply and the number of attempts. */
export function readChanges() {
  let lines = [];
  try {
    lines = fs.readFileSync(file(), "utf8").split("\n").filter(Boolean);
  } catch {
    return [];
  }
  const byId = new Map();
  for (const line of lines) {
    let item;
    try {
      item = JSON.parse(line);
    } catch {
      continue;
    }
    if (!item.change?.event_id) continue;
    const attempts = (byId.get(item.change.event_id)?.attempts ?? 0) + 1;
    byId.set(item.change.event_id, { ...item, attempts, first: byId.get(item.change.event_id)?.first ?? item.at });
  }
  return [...byId.values()].sort((a, b) => b.first.localeCompare(a.first));
}

export async function resend(eventId) {
  const found = readChanges().find((x) => x.change.event_id === eventId);
  if (!found) return null;
  // Sent again means the app may have moved on, so it is asked to plan rather than reuse the old answer.
  return deliver(found.change, undefined, true);
}

export const clearChanges = () => fs.rmSync(file(), { force: true });
