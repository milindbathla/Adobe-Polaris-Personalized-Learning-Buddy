// Edit forms, the before-and-after check, and the result.
import { read } from "../db.mjs";
import { callApp } from "../app.mjs";
import { TERMS, courseChange, courseChoices, courseRow, prereqText, saveCourse, saveTerm, studentCall, studentChange, termChange } from "../edit.mjs";
import { addCoursePost } from "./add_course.mjs";
import { announce, makeChange } from "../reprocess.mjs";
import { esc, href } from "../html.mjs";
import { changedView, checkView, undoFor } from "./changed.mjs";

const hidden = (fields) => [...fields].filter(([name]) => name !== "apply").map(([name, value]) => `<input type="hidden" name="${esc(name)}" value="${esc(value)}">`).join("");
const input = (name, label, extra = "") => `<label>${label} <input name="${name}" autocomplete="off" ${extra}></label> `;
const form = (kind, student, title, inputs) => `<div class="card"><h3>${title}</h3><form method="post" action="/edit">
  <input type="hidden" name="kind" value="${kind}"><input type="hidden" name="student" value="${esc(student)}">${inputs}<button>Check</button></form></div>`;
const options = (list) => list.map((o) => `<option value="${esc(o.id)}">${esc(o.name ?? o.id)}</option>`).join("");

const TITLES = { year_term: "Year and term", cpi: "CPI", completed: "Passed course", backlog: "Failed course (backlog)", clear_backlog: "Remove a backlog",
  current: "Current courses", evidence: "Add evidence for a skill", goal: "Main goal", hours: "Study time" };

/** The student's forms by kind, filled with what is there now; null for an unknown student. */
async function formsFor(id, fill = {}) {
  const [student] = await read("select cpi, current_year, current_term from student.student where student_id=$1 and invalid_at is null", [id]);
  if (!student) return null;
  const skills = await read("select id, name from kb.skill where invalid_at is null order by name");
  const goals = await read("select id, name from kb.goal_profile where invalid_at is null order by name");
  const used = await read("select doc->'active_goals' goals from student.engine_doc where student_id=$1 and part='goals' and invalid_at is null", [id]);
  const next = `G${Math.max(0, ...(used[0]?.goals ?? []).map((g) => Number(String(g.goal_id).replace(/\D/g, "")) || 0)) + 1}`;
  const taking = (await read("select code from student.course_record where student_id=$1 and status='current' and invalid_at is null order by code", [id])).map((r) => r.code).join(", ");
  const [prefs] = await read("select doc->>'hours_per_week' hours from student.engine_doc where student_id=$1 and part='preferences' and invalid_at is null", [id]);
  const term = input("term", "Term", `required placeholder="2026-ODD" value="${esc(fill.term ?? "")}"`);
  const course = input("code", "Course code", `required value="${esc(fill.code ?? "")}"`);
  const inputs = {
    year_term: input("year", "Year", `type="number" min="1" max="10" required value="${esc(fill.year ?? student.current_year)}"`) + input("term", "Current term", `required value="${esc(fill.term ?? student.current_term)}"`),
    cpi: input("cpi", "CPI", `type="number" step="0.01" min="0" max="10" required value="${esc(fill.value ?? student.cpi)}"`),
    completed: course + input("grade", "Grade", "required") + term,
    backlog: course + term,
    clear_backlog: course,
    current: `<p>This replaces the whole list.</p>${input("codes", "Course codes", `required size="40" value="${esc(fill.value ?? taking)}" placeholder="CHE311, CHE331"`)}`,
    evidence: `<p>Stored as evidence and the plan is redone. The mastery figure itself does not change from this.</p><label>Skill <select name="skill">${options(skills)}</select></label> ${input("correct", "Correct", 'type="number" min="0" required')}${input("total", "Out of", 'type="number" min="1" required')}`,
    goal: `<label>Goal <select name="profile">${options(goals)}</select></label> ${input("goal_id", "Goal id", `required value="${esc(next)}"`)}${input("target_date", "Target date", 'type="date"')}`,
    hours: input("hours", "Hours per week", `type="number" min="0" step="0.5" required value="${esc(fill.value ?? prefs?.hours ?? "")}"`),
  };
  return Object.fromEntries(Object.entries(inputs).map(([kind, html]) => [kind, form(kind, id, TITLES[kind], html)]));
}

/** One form for the side panel: {title, html}, or null when there is no such student or kind of change. */
export async function editForm(id, kind, fill) {
  if (!Object.hasOwn(TITLES, kind)) return null;
  const forms = await formsFor(id, fill);
  return forms && { title: TITLES[kind], html: forms[kind] };
}

export async function studentForms(id) {
  const forms = await formsFor(id);
  if (!forms) return `<h2>No student ${esc(id)}</h2>`;
  return `<p class="crumb"><a href="${href({ student: id })}">← Back to the student</a></p><h2>Edit ${esc(id)}</h2>
    <p class="sub">Nothing is saved until you press Apply. Each change is checked, saved and the student planned again; the app keeps the old plan if the new one fails its checks.</p><div class="forms">${Object.values(forms).join("")}</div>`;
}

export async function courseForm(code) {
  const course = await courseRow(code);
  if (!course) return `<h2>No course ${esc(code)} in the current catalogue</h2>`;
  const { depts, types } = await courseChoices();
  const cell = (span, html) => `<div class="s${span}">${html}</div>`;
  const select = (name, title, options, chosen) => `<label>${title} <select name="${name}">${options.map((o) => `<option${o === chosen ? " selected" : ""}>${esc(o)}</option>`).join("")}</select></label>`;
  const required = prereqText(course.prereq_expr);
  return `<p class="crumb"><a href="${href({ page: "courses" })}">← Courses</a></p><h2>Edit course ${esc(code)}</h2>
    <p class="sub">Press Check to see what changes, then Apply. It is saved directly to the course; the app reads it within seconds and the affected students are planned again. The assessment side reads titles from another table.</p>
    <form method="post" action="/edit" class="course-form"><input type="hidden" name="kind" value="course"><input type="hidden" name="code" value="${esc(code)}"><input type="hidden" name="offered_sent" value="1">
    <div class="col"><section class="card"><h3>The course</h3><div class="fields">
      ${cell(12, input("title", "Title", `required value="${esc(course.title)}"`))}
      ${cell(3, select("dept", "Department", depts, course.dept))}${cell(6, select("type", "Category", types, course.type))}
      ${cell(3, input("credits", "Credits", `type="number" min="0" required value="${esc(course.credits)}"`))}</div></section>
    <section class="card"><h3>When it runs</h3><div class="fields">
      <fieldset class="s12"><legend>Offered in</legend>${TERMS.map(([name, term, words]) => `<label class="tick"><input type="checkbox" name="${name}"${course.offered_in.includes(term) ? " checked" : ""}> ${words}</label>`).join("")}</fieldset>
      ${cell(6, input("slot", "Timetable slot (optional)", `value="${esc(course.timetable_slot ?? "")}"`))}
      ${cell(6, input("earliest", "Not before semester (optional)", `type="number" min="0" max="8" value="${esc(Number(course.earliest) || "")}"`))}</div></section></div>
    <div class="col"><section class="card"><h3>Prerequisites</h3>
      <p class="hint">A comma means all of them, a slash means any one: <code>CHE212, MTH211 / SDS211</code>.</p><div class="fields">
      ${cell(12, required === null ? `<p class="hint">Required first is nested too deeply to edit here: <code>${esc(JSON.stringify(course.prereq_expr))}</code></p>` : input("prereqs", "Required first", `value="${esc(required)}"`))}
      ${cell(12, input("anti_reqs", "Cannot be taken with (anti-requisites)", `value="${esc(course.anti_req.join(", "))}"`))}</div></section>
    <p class="hint">Not editable here: the syllabus and textbooks (loaded from the catalogue), topics, and which programmes require the course.</p></div>
    <p class="actions course-actions"><button class="primary">Check</button> <a class="btn" href="${href({ page: "courses" })}">Cancel</a></p></form>`;
}

const EVENT_OF = { evidence: "evidence.recorded", goal: "goal.changed", hours: "preferences.changed" };
const studentKey = (student_id) => ({ student_id });
const savedRows = (changed) => Object.entries(changed).map(([name, [was, now]]) => [name, was, now]);
const pairs = (changed, side) => Object.entries(changed).map(([name, values]) => [name, values[side]]);

/** Handles a posted edit: a preview first, the change only when `apply` is set. */
export async function editPost(fields) {
  if (fields.get("kind") === "new_course") return addCoursePost(fields);
  const apply = fields.get("apply") === "1";
  const isCourse = fields.get("kind") === "course";
  const student = isCourse ? "" : fields.get("student");
  const back = isCourse ? href({ s: "kb", t: "course", row: JSON.stringify({ code: fields.get("code") }) }) : href({ student });
  const check = (title, now, after, note) => checkView({ title, now, after, note, fields, back });
  try {
    if (fields.get("kind") === "year_term") {
      const change = await termChange(fields);
      const { year, term, current } = change;
      if (!apply) return check(`Check the change for ${change.student}`, [["year", current.current_year], ["term", current.current_term]], [["year", year], ["term", term]], "<p>The student will be planned again.</p>");
      await saveTerm(change);
      const reply = await announce(makeChange({ type: "profile.changed", student: change.student, table: "student.student", key: studentKey(change.student),
        changed: { current_year: [current.current_year, year], current_term: [current.current_term, term] } }));
      const changed = { current_year: [current.current_year, year], current_term: [current.current_term, term] };
      return changedView({ title: `Saved for ${change.student}`, student: change.student, outcome: reply, back, saved: savedRows(changed), undo: undoFor("year_term", changed, change.student) });
    }
    if (isCourse) {
      const change = await courseChange(fields);
      const { code, changes, students } = change;
      const side = (i) => changes.map((c) => [c[1], c[i] === "" ? "none" : c[i]]);
      if (!apply) return check(`Check the change to ${code}`, side(2), side(3),
        `<p>${students.length} student${students.length === 1 ? " has" : "s have"} this course on record or in their plan${students.length ? `: ${esc(students.join(", "))}` : ""}.</p>`);
      await saveCourse(change);
      const reply = await announce(makeChange({ type: "kb.rebuilt", table: "kb.course", key: { code }, affected: students,
        changed: Object.fromEntries(changes.map((c) => [c[1], [c[2], c[3]]])) }));
      return changedView({ title: `Saved ${code}`, outcome: reply, back, saved: changes.map((c) => [c[1], c[2], c[3]]), extra: students.length ? `<p>Affected: ${esc(students.join(", "))}</p>` : "" });
    }
    const { tool, args } = studentCall(fields);
    const { student_id: id, ...changes } = args;
    const changed = await studentChange(fields, changes);
    if (!apply) return check(`Check the change for ${id}`, pairs(changed, 0), pairs(changed, 1), `<p>The app function <code>${esc(tool)}</code> will run, then the student is planned again.</p>`);
    const result = await callApp(tool, args);
    const reply = await announce(makeChange({ type: EVENT_OF[fields.get("kind")] ?? "profile.changed", student: id, table: fields.get("kind") === "cpi" ? "student.student" : "student", key: studentKey(id), changed, applied: result }), result);
    return changedView({ title: `Saved for ${id}`, student: id, outcome: reply, diff: result?.replan?.diff ?? result?.diff, raw: result, back,
      saved: savedRows(changed), undo: undoFor(fields.get("kind"), changed, id) });
  } catch (error) {
    return changedView({ title: "Not saved", student, outcome: { status: "not_saved", detail: error.message }, back });
  }
}
