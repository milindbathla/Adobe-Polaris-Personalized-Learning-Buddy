// Changes to data. Student data goes through the app's own functions on the gateway, which check it, keep history
// and plan again. A new course goes through the app too (pages/add_course.mjs). A course's own fields have no
// app function, so that edit is written here. No table or schema is ever changed.
import { read, write } from "./db.mjs";

const need = (fields, name) => {
  const value = (fields.get(name) ?? "").trim();
  if (!value) throw new Error(`${name} is required`);
  return value;
};
const number = (fields, name) => {
  const value = Number(need(fields, name));
  if (!Number.isFinite(value) || value < 0) throw new Error(`${name} must be a number of 0 or more`);
  return value;
};
const code = (fields) => need(fields, "code").toUpperCase();

// One entry per form: what it calls in the app, built from the form's fields.
const STUDENT_EDITS = {
  cpi: (f) => ["update_record", { cpi: number(f, "cpi") }],
  completed: (f) => ["update_record", { completed: [{ code: code(f), grade: need(f, "grade"), term: need(f, "term") }] }],
  backlog: (f) => ["update_record", { backlogs: [{ code: code(f), failed_term: need(f, "term") }] }],
  clear_backlog: (f) => ["update_record", { clear_backlogs: [code(f)] }],
  current: (f) => ["update_record", { current_courses: need(f, "codes").split(/[\s,]+/).filter(Boolean).map((c) => c.toUpperCase()) }],
  evidence: (f) => ["record_evidence", { evidence: [{ skill_id: need(f, "skill"), correct: number(f, "correct"), total: number(f, "total") }], source: "admin" }],
  goal: (f) => ["switch_goal", { new_profile_ref: need(f, "profile"), new_goal_id: need(f, "goal_id"), ...(f.get("target_date") ? { target_date: f.get("target_date") } : {}) }],
  hours: (f) => ["update_preferences", { patch: { hours_per_week: number(f, "hours") } }],
};

export function studentCall(fields) {
  const build = STUDENT_EDITS[fields.get("kind")];
  if (!build) throw new Error("Unknown kind of edit");
  const [name, args] = build(fields);
  return { tool: `recommendation.${name}`, args: { student_id: need(fields, "student"), ...args } };
}

// The app has no function for the year or the current term, so they are written here and the student planned again.
export async function termChange(fields) {
  const student = need(fields, "student");
  const year = number(fields, "year");
  const term = need(fields, "term").toUpperCase();
  if (!Number.isInteger(year) || year < 1 || year > 10) throw new Error("year must be a whole number from 1 to 10");
  if (!/^\d{4}-(ODD|EVEN|SUMMER)$/.test(term)) throw new Error("term must look like 2026-ODD, 2027-EVEN or 2027-SUMMER");
  const [current] = await read("select current_year, current_term from student.student where student_id=$1 and invalid_at is null", [student]);
  if (!current) throw new Error(`No student ${student}`);
  return { student, year, term, current };
}

export async function saveTerm({ student, year, term }) {
  await write("update student.student set current_year=$2, current_term=$3, origin='admin' where student_id=$1 and invalid_at is null", [student, year, term]);
}

/** A stored prerequisite expression as 'A, B / C': every comma part is needed, any one code of a slash part is
 *  enough. null when it is nested too deeply to be written that way. */
export function prereqText(expr) {
  if (!expr) return "";
  const any = (e) => (typeof e === "string" ? e : Array.isArray(e?.OR) && e.OR.every((c) => typeof c === "string") ? e.OR.join(" / ") : null);
  const parts = (Array.isArray(expr?.AND) ? expr.AND : [expr]).map(any);
  return parts.includes(null) ? null : parts.join(", ");
}

// The same reading as the app's parse_prereqs (backend/app/ingest/new_course.py).
function prereqExpr(text) {
  const parts = text.split(/,|;|&|\band\b/i)
    .map((part) => [...new Set(part.split(/\/|\||\bor\b/i).map((c) => c.replace(/[\s()]/g, "").toUpperCase()).filter(Boolean))])
    .filter((group) => group.length).map((group) => (group.length === 1 ? group[0] : { OR: group }));
  return parts.length === 0 ? null : parts.length === 1 ? parts[0] : { AND: parts };
}

export const TERMS = [["odd", "ODD", "Odd term"], ["even", "EVEN", "Even term"], ["summer", "SUMMER", "Summer"]];

export const courseRow = async (courseCode) => (await read(`select title, credits, dept, type, offered_in, prereq_expr, anti_req, timetable_slot,
  extra->>'earliest_semester' earliest from kb.course where code=$1 and invalid_at is null`, [courseCode]))[0];
export const courseChoices = async () => ({
  depts: (await read("select distinct dept from kb.course where invalid_at is null order by 1")).map((r) => r.dept),
  types: (await read("select distinct type from kb.course where invalid_at is null order by 1")).map((r) => r.type),
});

/** The posted course form against the stored course: only what differs. A field that was not posted is left alone. */
export async function courseChange(fields) {
  const courseCode = need(fields, "code");
  const credits = number(fields, "credits");
  if (!Number.isInteger(credits)) throw new Error("credits must be a whole number");
  const current = await courseRow(courseCode);
  if (!current) throw new Error(`No course ${courseCode} in the current catalogue`);
  const choices = await courseChoices();
  const changes = []; // [column, shown name, old as shown, new as shown, value to store]
  const change = (column, name, was, now, stored = now) => { if (String(was) !== String(now)) changes.push([column, name, was, now, stored]); };
  const text = (name) => (fields.get(name) ?? "").trim();

  change("title", "title", current.title, need(fields, "title"));
  change("credits", "credits", current.credits, credits);
  for (const [column, name, allowed] of [["dept", "department", choices.depts], ["type", "category", choices.types]]) {
    if (!fields.has(column)) continue;
    if (!allowed.includes(text(column))) throw new Error(`${name} must be one of ${allowed.join(", ")}`);
    change(column, name, current[column], text(column));
  }
  if (fields.has("offered_sent")) {
    const offered = TERMS.filter(([name]) => fields.get(name)).map(([, term]) => term);
    if (!offered.length) throw new Error("tick at least one term the course is offered in");
    const was = TERMS.map(([, term]) => term).filter((term) => current.offered_in.includes(term));
    change("offered_in", "offered in", was.join(", "), offered.join(", "), JSON.stringify(offered));
  }
  if (fields.has("slot")) change("timetable_slot", "timetable slot", current.timetable_slot ?? "", text("slot"), text("slot") || null);
  if (fields.has("earliest")) {
    const earliest = text("earliest") === "" ? 0 : Number(text("earliest"));
    if (!Number.isInteger(earliest) || earliest < 0 || earliest > 8) throw new Error("not before semester must be a whole number from 0 to 8");
    change("earliest", "not before semester", Number(current.earliest ?? 0), earliest);
  }
  if (fields.has("prereqs")) {
    const expr = prereqExpr(text("prereqs"));
    if (JSON.stringify(expr).includes(`"${courseCode}"`)) throw new Error("a course cannot require itself");
    change("prereq_expr", "required first", prereqText(current.prereq_expr), prereqText(expr), expr && JSON.stringify(expr));
  }
  if (fields.has("anti_reqs")) {
    const anti = [...new Set(text("anti_reqs").split(/[\s,]+/).filter(Boolean).map((c) => c.toUpperCase()))];
    if (anti.includes(courseCode)) throw new Error("a course cannot exclude itself");
    change("anti_req", "cannot be taken with", current.anti_req.join(", "), anti.join(", "), JSON.stringify(anti));
  }
  if (!changes.length) throw new Error("nothing was changed");

  // A change matters to students with the course on record and to those whose current plan includes it.
  const students = (await read(`select student_id from student.course_record where code=$1 and invalid_at is null
    union select d.student_id from student.engine_doc d cross join lateral jsonb_array_elements(d.doc->'plans') p
    where d.part='plans' and d.invalid_at is null and p->>'plan_version' = d.doc->>'current_plan_version'
      and jsonb_path_exists(p->'semester_plan', '$.** ? (@ == $code)', jsonb_build_object('code', $1::text))
    order by 1`, [courseCode])).map((r) => r.student_id);
  return { code: courseCode, changes, students };
}

export async function saveCourse({ code: courseCode, changes }) {
  // Column names come from the list in courseChange, never from the request.
  const sets = changes.map(([column], i) => (column === "earliest"
    ? `extra=jsonb_set(extra,'{earliest_semester}',to_jsonb($${i + 2}::int))` : `${column}=$${i + 2}`));
  // origin 'admin' stops a later data load from silently overwriting this edit (CLAUDE.md 9.2).
  await write(`update kb.course set ${sets.join(", ")}, origin='admin' where code=$1 and invalid_at is null`, [courseCode, ...changes.map((c) => c[4])]);
}

const document = async (student, part) => (await read("select doc from student.engine_doc where student_id=$1 and part=$2 and invalid_at is null", [student, part]))[0]?.doc;

/** What an app function is about to change, as {field: [old, new]}; read before the app is called. */
export async function studentChange(fields, args) {
  const student = fields.get("student");
  const record = async (course) => (await read("select status, grade, term from student.course_record where student_id=$1 and code=$2 and invalid_at is null order by status", [student, course]))[0] ?? null;
  switch (fields.get("kind")) {
    case "cpi": {
      const [row] = await read("select cpi from student.student where student_id=$1 and invalid_at is null", [student]);
      return { cpi: [row?.cpi ?? null, args.cpi] };
    }
    case "completed": return { [args.completed[0].code]: [await record(args.completed[0].code), { status: "completed", grade: args.completed[0].grade, term: args.completed[0].term }] };
    case "backlog": return { [args.backlogs[0].code]: [await record(args.backlogs[0].code), { status: "backlog", term: args.backlogs[0].failed_term }] };
    case "clear_backlog": return { [args.clear_backlogs[0]]: [await record(args.clear_backlogs[0]), null] };
    case "current": {
      const now = await read("select code from student.course_record where student_id=$1 and status='current' and invalid_at is null order by code", [student]);
      return { current_courses: [now.map((r) => r.code), args.current_courses] };
    }
    case "evidence": return { evidence: [null, args.evidence[0]] };
    case "goal": return { goal: [((await document(student, "goals"))?.active_goals ?? []).map((g) => g.profile_ref), args.new_profile_ref] };
    case "hours": return { hours_per_week: [(await document(student, "preferences"))?.hours_per_week ?? null, args.patch.hours_per_week] };
    default: return {};
  }
}
