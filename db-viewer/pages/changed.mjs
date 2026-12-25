// Before applying: Now and After. After applying: what became of the edit, in words.
import { badge, esc, href, label } from "../html.mjs";
import { banner } from "../ui.mjs";
import { STATUS } from "./changes.mjs";

const SHOWN = 20;
const words = (value) => {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.length ? value.map(words).join(", ") : "none";
  if (typeof value === "object") return Object.entries(value).map(([name, v]) => `${label(name)}: ${words(v)}`).join(", ");
  return String(value);
};
const rows = (pairs) => `<table>${pairs.map(([name, value]) => `<tr><th scope="row">${esc(label(name))}</th><td>${esc(words(value))}</td></tr>`).join("")}</table>`;
const hidden = (fields) => [...fields].filter(([name]) => name !== "apply").map(([name, value]) => `<input type="hidden" name="${esc(name)}" value="${esc(value)}">`).join("");

/** The check step. `now` and `after` are [name, value] pairs; `note` is HTML. Nothing is saved until Apply. */
export const checkView = ({ title, now, after, note = "", fields, back }) => `<h2>${esc(title)}</h2><p class="sub">Nothing is saved yet.</p>
  <div class="compare"><div><h3>Now</h3>${rows(now)}</div><div class="after"><h3>After</h3>${rows(after)}</div></div>${note}
  <form method="post" action="/edit">${hidden(fields)}<input type="hidden" name="apply" value="1"><button class="primary">Apply</button> <a class="btn" href="${back}">Back</a></form>`;

const HEADLINES = {
  done: ["good", "Planned again."],
  plan_rejected: ["warn", "The plan was not updated.", "The app checked the new plan and rejected it:"],
  restart_needed: ["warn", "Restart needed."],
  pending: ["warn", "Waiting to be sent."],
  failed: ["bad", "Not applied."],
  not_saved: ["bad", "Nothing was changed."],
};

const list = (title, items, line) => (items?.length
  ? `<h4>${title} <small>${items.length}</small></h4><ul>${items.slice(0, SHOWN).map((x) => `<li>${esc(line(x))}</li>`).join("")}${
    items.length > SHOWN ? `<li><small>and ${items.length - SHOWN} more</small></li>` : ""}</ul>` : "");

// The app's plan difference (recommendation_system/src/plandiff.py).
function planChanges(diff) {
  if (!diff) return '<p class="empty">The app did not send a list of plan changes.</p>';
  const courses = list("Added", diff.courses_added, (c) => `${c.code} · ${c.term}`)
    + list("Removed", diff.courses_removed, (c) => `${c.code} · ${c.term}`)
    + list("Moved", diff.courses_moved, (c) => `${c.code} · ${c.from_term} → ${c.to_term}`);
  const blocks = list("Added", diff.blocks_created, (b) => `${b.title} · ${words(b.time)}`)
    + list("Cancelled", diff.blocks_cancelled, (b) => `${b.title} · ${words(b.time)}`)
    + list("Moved", diff.blocks_moved, (b) => `${b.title} · ${words(b.from_time)} → ${words(b.to_time)}`);
  if (!courses && !blocks) return "<p>No courses or study blocks changed.</p>";
  const said = diff.explanations?.length ? `<details><summary>In the app's words (${diff.explanations.length})</summary><ul>${diff.explanations.slice(0, 60).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : "";
  return `<div class="compare"><div><h3>Courses</h3>${courses || "<p>No change.</p>"}</div><div><h3>Study blocks</h3>${blocks || "<p>No change.</p>"}</div></div>${said}`;
}

const perStudent = (students) => (students?.length > 1 ? `<h3>Students</h3><ul>${students.map((s) => {
  const [text, tone] = STATUS[s.status] ?? [s.status, ""];
  return `<li><a href="${href({ student: s.student_id })}">${esc(s.student_id)}</a> ${badge(text, tone)} ${esc(s.detail ?? "")}</li>`;
}).join("")}</ul>` : "");

/** The form that puts the old value back, as {href, text}, or null when no form can. `changed` is {field: [old, new]}. */
export function undoFor(kind, changed, student) {
  const [[name, [was]] = [null, [null]]] = Object.entries(changed ?? {});
  const to = (change, extra, text) => ({ href: href({ student, change, ...extra }), text });
  if (kind === "clear_backlog" && was?.status === "backlog" && was.term) return to("backlog", { code: name, term: was.term }, "Put the backlog back");
  if (kind === "backlog" && name && was === null) return to("clear_backlog", { code: name }, "Remove this backlog again");
  if (kind === "cpi" && was !== null) return to("cpi", { value: String(was) }, `Set CPI back to ${was}`);
  if (kind === "hours" && was !== null) return to("hours", { value: String(was) }, `Set study time back to ${was}`);
  if (kind === "current" && was?.length) return to("current", { value: was.join(", ") }, "Put the old course list back");
  const [year, term] = [changed?.current_year?.[0], changed?.current_term?.[0]];
  if (kind === "year_term" && year && term) return to("year_term", { year: String(year), term }, "Set year and term back");
  return null;
}

const savedList = (saved) => (saved.length ? `<h3>What was saved</h3><div class="w"><table><thead><tr><th>Field</th><th>Before</th><th>After</th></tr></thead><tbody>${saved.map(([name, was, now]) =>
  `<tr><th scope="row">${esc(label(name))}</th><td>${esc(words(was))}</td><td>${esc(words(now))}</td></tr>`).join("")}</tbody></table></div>` : "");

/** What happened. `diff` is shown only when the new plan was accepted; `extra` is HTML. */
export function changedView({ title, student, outcome, diff, raw, back, extra = "", saved: values = [], undo }) {
  const [tone, headline, lead] = HEADLINES[outcome.status] ?? HEADLINES.failed;
  const said = outcome.detail ? ` ${lead ? `${lead} ` : ""}${esc(outcome.detail)}` : "";
  const saved = outcome.status !== "not_saved";
  // A rejected or delayed plan does not take the edit back: say so, or it reads like a failure.
  const kept = saved && outcome.status !== "done" ? `<br><b>Your change is saved.</b>${outcome.status === "plan_rejected" ? " Only the plan stayed as it was." : ""}` : "";
  return `<h2>${esc(title)}</h2>${banner(tone, `<b>${headline}</b>${said}${kept}`)}
    ${savedList(values)}${undo ? `<p><a class="btn" href="${undo.href}">${esc(undo.text)}</a> <small>Opens the form filled with the old value; you still check and apply it.</small></p>` : ""}
    ${outcome.status === "done" ? planChanges(diff) : ""}${perStudent(outcome.students)}${extra}
    ${raw ? `<details><summary>What the app returned</summary><pre>${esc(JSON.stringify(raw, null, 2).slice(0, 20000))}</pre></details>` : ""}
    <p class="actions"><a class="btn dark" href="${back}">${student ? `Back to ${esc(student)}` : "Back"}</a>${saved ? `<a class="btn" href="${href({ page: "changes" })}">All changes</a>` : ""}</p>`;
}
