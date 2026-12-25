// "Add a course": one institute course into every table it belongs in. The app does the work (gateway tools
// kb.course_options, kb.propose_course, kb.map_topic_skills, kb.preview_course, kb.add_course; backend/app/ingest/new_course.py, D98):
// it checks the course, writes the catalogue, offering, prerequisites, planner course, topics and skill map in one
// transaction, and rebuilds the search and onboarding indexes. The viewer only collects the answers, shows the
// check, and announces the change so the affected students are planned again.
import { callApp } from "../app.mjs";
import { announce, makeChange } from "../reprocess.mjs";
import { esc, href, label } from "../html.mjs";
import { banner } from "../ui.mjs";
import { changedView } from "./changed.mjs";

const CATEGORY_WORDS = {
  DE: "Departmental elective (an open elective for other programmes)",
  OE: "Open elective for every programme",
  HSS: "Humanities and social sciences",
  DC: "Departmental core: required by the programmes chosen below",
  IC: "Institute core",
  ESO: "Engineering science option",
};
const REQUIRED = ["DC", "IC", "ESO"];
const PARITIES = [["odd", "ODD", "Odd term"], ["even", "EVEN", "Even term"], ["summer", "SUMMER", "Summer"]];

const value = (fields, name) => (fields?.get(name) ?? "").trim();
const field = (fields, name, text, extra = "") => `<label>${text} <input name="${name}" autocomplete="off" value="${esc(value(fields, name))}" ${extra}></label> `;
const area = (fields, name, text, rows = 5) => `<label class="full">${text}<textarea name="${name}" rows="${rows}">${esc(value(fields, name))}</textarea></label>`;
const hidden = (fields, skip = []) => [...fields].filter(([name]) => !["apply", ...skip].includes(name))
  .map(([name, v]) => `<input type="hidden" name="${esc(name)}" value="${esc(v)}">`).join("");
const split = (text) => text.split(/[\s,]+/).map((c) => c.trim()).filter(Boolean);

/** The form's answers as the app's CourseDraft. */
export function draftFrom(fields, programmes) {
  const number = (name) => (value(fields, name) === "" ? undefined : Number(value(fields, name)));
  const rows = Number(value(fields, "topic_rows")) || 0;
  const topics = [];
  for (let i = 0; i < rows; i += 1) {
    const title = value(fields, `t${i}_title`);
    if (!title) continue;
    const skill = value(fields, `t${i}_skill`);
    const fresh = value(fields, `t${i}_new`);
    topics.push({ title, ...(skill ? { skill_id: skill } : {}), ...(fresh ? { new_skill: fresh } : {}) });
  }
  // The app needs hours for every topic: the course's credits x 10, shared equally between its topics.
  const hours = Math.round((100 * (number("credits") ?? 0)) / topics.length) / 10;
  for (const topic of topics) topic.study_hours = hours;
  return {
    code: value(fields, "code"), title: value(fields, "title"), dept: value(fields, "dept"), category: value(fields, "category"),
    credits: number("credits") ?? 0, lecture: number("lecture") ?? 0, tutorial: number("tutorial") ?? 0, practical: number("practical") ?? 0, design: number("design") ?? 0,
    required_by: programmes.filter((p) => fields.get(`req_${p.id}`)).map((p) => ({ programme_id: p.id, semester: number(`sem_${p.id}`) ?? 0 })),
    offered: PARITIES.filter(([name]) => fields.get(name)).map(([, parity]) => parity),
    slot: value(fields, "slot"), hard_prereqs: value(fields, "hard_prereqs"), soft_prereqs: value(fields, "soft_prereqs"),
    anti_reqs: split(value(fields, "anti_reqs")), ...(number("earliest") !== undefined ? { earliest_semester: number("earliest") } : {}),
    syllabus: value(fields, "syllabus"), textbooks: value(fields, "textbooks"), topics,
  };
}

async function choices() {
  return callApp("kb.course_options", {});
}

// The admin names the topics; the model chooses the skill each builds when the form is checked (to-do mx83gejahk55).
// One empty box follows the filled ones, and typing in it brings the next. Enter moves on instead of checking the form.
const TOPICS_SCRIPT = `(()=>{const list=document.getElementById("topic-list"),count=document.querySelector("[name=topic_rows]");
list.addEventListener("input",(e)=>{if(!e.target.value.trim()||e.target!==list.lastElementChild)return;
const next=e.target.cloneNode(),n=list.children.length;next.value="";next.name="t"+n+"_title";next.setAttribute("aria-label","Topic "+(n+1));list.append(next);count.value=n+1;});
list.addEventListener("keydown",(e)=>{if(e.key!=="Enter")return;e.preventDefault();e.target.nextElementSibling?.focus();});})()`;

function topicRows(fields) {
  const titles = Array.from({ length: Number(value(fields, "topic_rows")) || 0 }, (_, i) => value(fields, `t${i}_title`)).filter(Boolean);
  const boxes = [...titles, ""].map((title, i) => `<input name="t${i}_title" value="${esc(title)}" aria-label="Topic ${i + 1}" placeholder="Add a topic" autocomplete="off">`).join("");
  return `<input type="hidden" name="topic_rows" value="${titles.length + 1}"><div id="topic-list">${boxes}</div><script>${TOPICS_SCRIPT}</script>`;
}

const card = (title, hint, body, extra = "") => `<section class="card"${extra}><h3>${title}</h3>${hint ? `<p class="hint">${hint}</p>` : ""}${body}</section>`;
/** A field that takes `span` of the card's 12 columns. */
const cell = (span, html) => `<div class="s${span}">${html}</div>`;

/** The form, filled with `fields` (a re-render after Propose or Back). `note` is HTML above it, `topicNote` above the topics. */
export async function addCourseForm(fields = new URLSearchParams(), note = "", topicNote = "") {
  let opts;
  try {
    opts = await choices();
  } catch (error) {
    return `<h2>Add a course</h2>${banner("bad", `<b>The app is needed for this page.</b> ${esc(error.message)}`)}`;
  }
  const first = !fields.has("code");
  const ticked = (name, on) => (first ? on : Boolean(fields.get(name)));
  const category = value(fields, "category") || "DE";
  const programmes = opts.programmes.map((p) => `<tr><td><label class="tick"><input type="checkbox" name="req_${esc(p.id)}"${fields.get(`req_${p.id}`) ? " checked" : ""}> ${esc(p.name)}</label></td>
    <td><input name="sem_${esc(p.id)}" type="number" min="1" max="8" value="${esc(value(fields, `sem_${p.id}`))}" aria-label="Semester in ${esc(p.name)}"></td></tr>`).join("");
  const terms = Object.entries(opts.terms ?? {}).map(([parity, t]) => `${parity.toLowerCase()}: ${t.term}`).join(", ");
  const hours = [["lecture", "Lecture (L)"], ["tutorial", "Tutorial (T)"], ["practical", "Practical (P)"], ["design", "Design (D)"]]
    .map(([name, words]) => cell(3, field(fields, name, words, 'type="number" min="0" step="0.5"'))).join("");

  return `<p class="crumb"><a href="${href({ page: "courses" })}">← Courses</a></p><h2>Add a course</h2>
    <p class="sub">Nothing is saved until you press Check, read the result and press Apply. A reset of the database removes the course again.</p>${note}
    <form method="post" action="/edit" class="course-form"><input type="hidden" name="kind" value="new_course">
    <button class="primary" style="position:absolute;left:-9999px" tabindex="-1" aria-hidden="true">Check</button>
    <div class="col">
    ${card("The course", "", `<div class="fields">
      ${cell(3, field(fields, "code", "Course code", 'required placeholder="CHE499"'))}${cell(9, field(fields, "title", "Title", "required"))}
      ${cell(3, `<label>Department <select name="dept">${opts.departments.map((d) => `<option${d === value(fields, "dept") ? " selected" : ""}>${esc(d)}</option>`).join("")}</select></label>`)}
      ${cell(6, `<label>Category <select name="category">${opts.categories.map((c) => `<option value="${c}"${c === category ? " selected" : ""}>${c}: ${esc(CATEGORY_WORDS[c] ?? c)}</option>`).join("")}</select></label>`)}
      ${cell(3, field(fields, "credits", "Credits", `type="number" min="1" max="${opts.settings?.max_credits ?? 30}" required`))}
      ${hours}</div>`)}
    ${card("When it runs", `Offering rows go into the latest loaded terms (${esc(terms || "none loaded")}).`, `<div class="fields">
      <fieldset class="s12"><legend>Offered in</legend>${PARITIES.map(([name, , words]) => `<label class="tick"><input type="checkbox" name="${name}"${ticked(name, name !== "summer") ? " checked" : ""}> ${words}</label>`).join("")}</fieldset>
      ${cell(6, field(fields, "slot", "Timetable slot (optional)", 'placeholder="SLOT-4"'))}${cell(6, field(fields, "earliest", "Not before semester (optional)", 'type="number" min="0" max="8"'))}</div>`)}
    ${card("Prerequisites (optional)", "A comma means all of them, a slash means any one: <code>CHE212, MTH211 / SDS211</code>. A code that is not in the course list yet is kept and reported, not enforced.", `<div class="fields">
      ${cell(6, field(fields, "hard_prereqs", "Required first"))}${cell(6, field(fields, "soft_prereqs", "Recommended first"))}
      ${cell(12, field(fields, "anti_reqs", "Cannot be taken with (anti-requisites)"))}</div>`)}
    ${card("Programmes that require it", "Only for DC, IC and ESO. Tick a programme and give the semester its template puts the course in. Its students are planned again.",
      `<p class="not-needed">Not needed for this category.</p><div class="w"><table><thead><tr><th>Programme</th><th>Semester</th></tr></thead><tbody>${programmes}</tbody></table></div>`, ' data-programmes')}
    </div><div class="col">
    ${card("Syllabus", "", `${area(fields, "syllabus", "Course content, as the catalogue would print it", 7)}${area(fields, "textbooks", "Textbooks and references (optional)", 3)}`)}
    ${card("Topics", "Fill them in yourself, or suggest them from the syllabus and edit. Check picks the skill each topic builds, and each skill's weight is its share of the topics.",
      `${topicNote}<p class="suggest"><button name="action" value="propose" formaction="/edit#topics" formnovalidate>Propose topics from the syllabus</button> <small>May ask the model once. Replaces the topics below; nothing is saved.</small></p>${topicRows(fields)}`, ' id="topics"')}
    </div>
    <p class="actions course-actions"><button class="primary">Check</button> <a class="btn" href="${href({ page: "courses" })}">Cancel</a><small>Shows what would be written, before anything is saved.</small></p></form>`;
}

const rows = (pairs) => `<table>${pairs.map(([name, v]) => `<tr><th scope="row">${esc(label(name))}</th><td>${esc(v)}</td></tr>`).join("")}</table>`;
const words = (v) => (v === null || v === undefined || v === "" ? "—" : Array.isArray(v) ? (v.length ? v.join(", ") : "none") : typeof v === "object" ? JSON.stringify(v) : String(v));

function checkPage(fields, p, mapped = { topics: [], notes: [] }) {
  const c = p.course;
  const needsConfirm = REQUIRED.includes(c.type) || p.programmes.length > 0;
  const details = [["code", p.code], ["title", c.title], ["department", c.dept], ["credits", c.credits], ["type", c.type],
    ["offered", words(c.offered_in)], ["required first", c.prereq_expr ? JSON.stringify(c.prereq_expr) : "nothing"],
    ["fixed slots", words(Object.entries(c.slot_for ?? {}).map(([k, v]) => `${k}: ${v}`))],
    ["template semesters", words(Object.entries(c.template_semesters ?? {}).map(([k, v]) => `${k}: ${v}`))],
    ["not before semester", c.earliest_semester || "no limit"]];
  const byTitle = new Map(mapped.topics.map((m) => [m.title, m.source === "model" ? "chosen by the model" : m.source === "vectors" ? `closest stored skill${m.score ? ` (${m.score})` : ""}` : ""]));
  const topics = p.topics.length ? `<div class="w"><table><thead><tr><th>Topic</th><th>Skill</th><th>Weight</th></tr></thead><tbody>${p.topics.map((t) =>
    `<tr><td>${esc(t.id)} ${esc(t.title)}</td><td>${esc(t.skill_id)}${p.new_skills.some((s) => s.id === t.skill_id) ? " <small>(new)</small>" : ""}${byTitle.get(t.title) ? ` <small>· ${esc(byTitle.get(t.title))}</small>` : ""}</td><td class="num">${esc(t.weight)}</td></tr>`).join("")}</tbody></table></div>` : "<p>No topics.</p>";
  const tables = Object.entries(p.rows).map(([table, n]) => [table, n]);
  const affected = p.affected_students.length;
  return `<h2>Check the new course ${esc(p.code)}</h2><p class="sub">Nothing is saved yet.</p>
    ${p.warnings.length ? banner("warn", `<b>Please read:</b><ul>${p.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>`) : ""}
    <div class="compare"><div><h3>The course</h3>${rows(details)}</div><div class="after"><h3>Rows written</h3>${rows(tables)}</div></div>
    <h3>Topics and skills</h3>${(mapped.notes ?? []).length ? banner("warn", `<ul>${mapped.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`) : ""}${topics}
    <p>${affected ? `${affected} student${affected === 1 ? "" : "s"} will be planned again: ${esc(p.affected_students.join(", "))}.` : "No student's plan is affected now; the planner can choose it from now on."}</p>
    <form method="post" action="/edit">${hidden(fields, ["reason", "confirm", "action"])}<input type="hidden" name="apply" value="1">
      <div class="card"><label class="full">Why is it added? (kept with the change) <input name="reason" required size="60" autocomplete="off"></label>
      ${needsConfirm ? `<label class="full">This changes what ${p.programmes.length ? esc(p.programmes.map((x) => x.id).join(", ")) : "students"} must take. Type <b>${esc(p.code)}</b> to confirm <input name="confirm" required autocomplete="off"></label>` : ""}</div>
      <p class="actions"><button class="primary">Apply</button> <button name="action" value="form" formnovalidate class="btn">Back to the form</button></p></form>`;
}

/** Asks the app which skill each named topic builds and writes the answer into `fields` (t{i}_skill or t{i}_new),
 *  replacing any earlier answer, so the check page shows it and carries it to Apply. */
async function mapSkills(fields) {
  const rows = Number(value(fields, "topic_rows")) || 0;
  for (const name of [...fields.keys()]) if (/^t\d+_(skill|new|score)$/.test(name)) fields.delete(name);
  const at = [];
  const topics = [];
  for (let i = 0; i < rows; i += 1) {
    const title = value(fields, `t${i}_title`);
    if (!title) continue;
    at.push(i);
    topics.push({ title });
  }
  if (!topics.length) return { topics: [], notes: [] };
  const got = await callApp("kb.map_topic_skills", { topics, title: value(fields, "title") });
  got.topics.forEach((m, k) => {
    if (m.skill_id) fields.set(`t${at[k]}_skill`, m.skill_id);
    else if (m.new_skill) fields.set(`t${at[k]}_new`, m.new_skill);
  });
  return got;
}

/** Posted from the form: propose, check, apply, or back to the form. Returns the page's HTML. */
export async function addCoursePost(fields) {
  const action = fields.get("action");
  fields.delete("action");
  const back = href({ page: "add_course" });
  try {
    if (action === "form") return addCourseForm(fields);
    if (action === "propose") {
      const got = await callApp("kb.propose_course", { syllabus: value(fields, "syllabus"), title: value(fields, "title") });
      const next = new URLSearchParams([...fields].filter(([name]) => !/^t\d+_/.test(name) && name !== "topic_rows"));
      got.topics.forEach((t, i) => next.set(`t${i}_title`, t.title));
      next.set("topic_rows", String(got.topics.length));
      const how = got.used_model ? "The model split the syllabus." : "From the syllabus headings.";
      return addCourseForm(next, "", banner(got.topics.length ? "good" : "warn", `<b>${got.topics.length} topics proposed.</b> ${esc(how)} Edit them as needed; the skills are chosen when you press Check.${
        (got.notes ?? []).length ? `<ul>${got.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}`));
    }
    const { programmes } = await choices();
    if (fields.get("apply") !== "1") {
      const mapped = await mapSkills(fields);
      return checkPage(fields, await callApp("kb.preview_course", { draft: draftFrom(fields, programmes) }), mapped);
    }
    // Apply saves the mapping the check page showed (carried in its hidden fields), not a new model answer
    const draft = draftFrom(fields, programmes);
    const reason = value(fields, "reason");
    if (!reason) throw new Error("a reason is required");
    const preview = await callApp("kb.preview_course", { draft });
    if ((REQUIRED.includes(preview.course.type) || preview.programmes.length) && value(fields, "confirm").toUpperCase() !== preview.code)
      throw new Error(`type ${preview.code} to confirm a course that programmes require`);
    const saved = await callApp("kb.add_course", { draft, reason, actor: "db-viewer" });
    const c = saved.course;
    const reply = await announce(makeChange({ type: "kb.rebuilt", table: "kb.course", key: { code: saved.code }, affected: saved.affected_students,
      changed: { [saved.code]: [null, { title: c.title, dept: c.dept, type: c.type, credits: c.credits }] } }));
    const written = Object.entries(saved.rows).filter(([, n]) => n).map(([table, n]) => [table, null, `${n} row${n === 1 ? "" : "s"}`]);
    return changedView({ title: `Saved ${saved.code}`, outcome: reply, back: href({ page: "courses", q: saved.code }), saved: written,
      extra: `<p>Search, chat and onboarding indexes are being rebuilt in the background (ingest run ${esc(saved.run.run_id)}). <a href="${href({ page: "add_course", reindex: String(saved.run.run_id) })}">See how that went</a> · <a href="${href({ s: "kb", t: "course", row: JSON.stringify({ code: saved.code }) })}">Open the course</a></p>` });
  } catch (error) {
    // the app answers "INVALID_ARGUMENTS: first reason; second reason" (agent_gateway/kb_tools.py)
    const problems = String(error.message).replace(/^[A-Z_]+: /, "").split("; ").filter(Boolean);
    return addCourseForm(fields, banner("bad", `<b>Not saved.</b><ul>${problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>`))
      .catch(() => changedView({ title: "Not saved", outcome: { status: "not_saved", detail: error.message }, back }));
  }
}

/** How the index rebuild after an add went. */
export async function reindexView(runId) {
  let status;
  try {
    status = await callApp("kb.course_reindex_status", { run_id: Number(runId) });
  } catch (error) {
    return `<h2>Index rebuild</h2>${banner("bad", esc(error.message))}`;
  }
  const steps = Object.entries(status.steps ?? {});
  const tone = status.status === "done" ? "good" : status.status === "done_with_issues" ? "warn" : "";
  return `<p class="crumb"><a href="${href({ page: "courses" })}">← Courses</a></p><h2>Index rebuild for run ${esc(runId)}</h2>
    ${banner(tone, `<b>${esc(label(status.status ?? "unknown"))}</b>${status.status === "pending" || status.status === "running" ? " Refresh in a little while." : ""}`)}
    ${steps.length ? `<div class="w"><table><thead><tr><th>Step</th><th>OK</th><th>Seconds</th><th>Detail</th></tr></thead><tbody>${steps.map(([name, s]) =>
      `<tr><td>${esc(label(name))}</td><td>${s.ok ? "Yes" : "No"}</td><td class="num">${esc(s.seconds)}</td><td>${esc(s.error ?? Object.entries(s).filter(([k]) => !["ok", "seconds"].includes(k)).map(([k, v]) => `${k}: ${v}`).join(", "))}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <p><small>Without an embedding provider the course is still found by its words; its vector is added the next time the index is embedded (make search-embed).</small></p>`;
}
