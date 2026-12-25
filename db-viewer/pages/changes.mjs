// Every edit announced from this viewer and what became of it.
import { badge, esc, friendly } from "../html.mjs";
import { readChanges } from "../reprocess.mjs";

export const STATUS = {
  done: ["Done", "good"], plan_rejected: ["Plan not changed", "warn"], restart_needed: ["Restart needed", "warn"],
  pending: ["Not sent yet", "warn"], failed: ["Not applied", "bad"],
};

const value = (v) => (v === null || v === undefined ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v));

const step = (n, title, note) => `<li><i>${n}</i><b>${title}</b><small>${note}</small></li>`;
const EMPTY = `<div class="card nothing"><svg width="96" height="72" viewBox="0 0 96 72" fill="none" aria-hidden="true"><rect x="14" y="8" width="52" height="58" rx="8" fill="#eef2ff" stroke="#b9c4f5"/><path d="M24 24h30M24 34h30M24 44h18" stroke="#8fa0ee" stroke-width="3" stroke-linecap="round"/><circle cx="68" cy="48" r="17" fill="#fff" stroke="#3b63fb" stroke-width="3"/><path d="M68 40v9l6 4" stroke="#3b63fb" stroke-width="3" stroke-linecap="round"/></svg>
  <h3>No edits yet.</h3><p>Every change made in this viewer will be listed here.</p>
  <ol>${step(1, "Edit a record", "From a student or course page")}${step(2, "Sent for re-processing", "The change is passed on")}${step(3, "Listed here", "With its time and result")}</ol></div>`;

export function changesView() {
  const changes = readChanges();
  const rows = changes.map(({ change, reply, attempts, first }) => {
    const [words, tone] = STATUS[reply.status] ?? [reply.status, ""];
    const what = Object.entries(change.payload.changed).map(([name, [was, now]]) => `<b>${esc(name)}</b>: ${esc(value(was))} → ${esc(value(now))}`).join("<br>");
    const who = change.student_id ?? (change.payload.affected_students.join(", ") || "no students");
    const resend = reply.status === "done" ? "" : `<form method="post" action="/resend"><input type="hidden" name="event_id" value="${esc(change.event_id)}"><button>Send again</button></form>`;
    return `<tr><td>${esc(friendly(first.replace(/\.\d+Z$/, "Z")))}</td><td>${esc(change.event_type)}<br><small>${esc(who)}</small></td><td>${what}</td>
      <td>${badge(words, tone)}${attempts > 1 ? ` <small>${attempts} attempts</small>` : ""}<br><small class="clip" title="${esc(reply.detail)}">${esc(reply.detail)}</small>${resend}</td></tr>`;
  }).join("");
  return `<h2>Changes <small>${changes.length}</small></h2>
    <p class="sub">Each edit made here is sent on for re-processing${process.env.REPROCESS_URL ? " to the buddy" : "; no buddy is connected yet, so the built-in handler is used"}. Times are in UTC.</p>
    ${changes.length ? `<div class="w"><table><thead><tr><th>When</th><th>Event</th><th>What changed</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table></div>` : EMPTY}`;
}
