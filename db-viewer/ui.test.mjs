// The app-like pages. Reads the local database only; nothing is changed.
// Run: node --env-file=<.env with DATABASE_URL> --test ui.test.mjs
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { after, before, test } from "node:test";
import pg from "pg";
import { assertLocal } from "./db.mjs";
import { changedView, checkView, undoFor } from "./pages/changed.mjs";
import { zoomFactor } from "./pages/map.mjs";

const PORT = 4195;
const READ_ONLY_PORT = 4196;
const servers = [];
let db, student;
const q = async (sql, args) => (await db.query(sql, args)).rows;
const get = async (params = {}, port = PORT) => (await fetch(`http://127.0.0.1:${port}/?${new URLSearchParams(params)}`)).text();
const section = (body, id) => body.match(new RegExp(`<section id="${id}">([\\s\\S]*?)</section>`))?.[1];
const nav = (body) => body.match(/<nav class="side"[\s\S]*?<\/nav>/)?.[0] ?? "";
const start = async (port, env = {}) => {
  const server = spawn("node", [fileURLToPath(new URL("server.mjs", import.meta.url))], { env: { ...process.env, PORT: String(port), ...env }, stdio: ["ignore", "pipe", "inherit"] });
  servers.push(server);
  await new Promise((ok, fail) => {
    server.stdout.once("data", ok);
    server.once("exit", (code) => fail(new Error(`viewer exited ${code}`)));
  });
};

before(async () => {
  assertLocal(process.env.DATABASE_URL);
  db = new pg.Client({ connectionString: process.env.DATABASE_URL });
  await db.connect();
  [student] = await q(`select s.student_id, s.cpi, s.current_year from student.student s where s.invalid_at is null
    and exists (select 1 from student.course_record r where r.student_id=s.student_id and r.status='current' and r.invalid_at is null) order by 1 limit 1`);
  await start(PORT);
  await start(READ_ONLY_PORT, { VIEWER_READ_ONLY: "1" });
});
after(async () => { for (const s of servers) s.kill(); await db?.end(); });

// ---------------------------------------------------------------- shell
test("the sidebar has the app's five places and reset, with the current one marked", async () => {
  const side = nav(await get());
  for (const name of ["Students", "Courses", "Coverage", "Database", "Changes", "Reset to base"]) assert.match(side, new RegExp(`>${name}<`), name);
  assert.match(side, /aria-current="page"[^>]*>Students</);
  assert.match(nav(await get({ page: "coverage" })), /aria-current="page"[^>]*>Coverage</);
});

test("the table list is on the database pages only", async () => {
  assert.doesNotMatch(await get(), /id="filter"/);
  for (const params of [{ page: "database" }, { page: "map" }, { s: "student", t: "student" }]) assert.match(await get(params), /id="filter"/, JSON.stringify(params));
});

test("nothing is fetched from outside", async () => {
  assert.doesNotMatch(await get({ student: student.student_id }), /(src|href)="https?:\/\/|@import|url\(["']?https?:/);
});

// ---------------------------------------------------------------- students
test("students can be searched by id and filtered by year", async () => {
  const ids = (body) => [...body.matchAll(/<tr data-row data-href="\?student=([^"]+)"/g)].map((m) => decodeURIComponent(m[1]));
  const part = student.student_id.slice(-3);
  const found = ids(await get({ q: part }));
  assert.ok(found.includes(student.student_id) && found.every((id) => id.includes(part)), found.join());
  const [{ n }] = await q("select count(*)::int n from student.student where invalid_at is null and current_year=$1", [student.current_year]);
  assert.equal(ids(await get({ year: String(student.current_year) })).length, n);
  assert.match(await get({ q: "zzzz-none" }), /No rows to show\./);
  assert.equal((await get({ year: "' or 1=1 --" })).includes("could not be built"), false);
});

// ---------------------------------------------------------------- one student
test("the student page shows four cards, each with its own change link", async () => {
  const profile = section(await get({ student: student.student_id }), "profile");
  for (const label of ["CPI", "Year and term", "Goal", "Study time"]) assert.match(profile, new RegExp(`>${label}<`), label);
  for (const kind of ["cpi", "year_term", "goal", "hours"]) assert.match(profile, new RegExp(`change=${kind}"`), kind);
});

test("current courses are listed apart from completed ones, with their own actions", async () => {
  const courses = section(await get({ student: student.student_id }), "courses");
  assert.match(courses, />This term</);
  assert.match(courses, />Completed</);
  assert.match(courses, /change=completed&amp;code=/);
  assert.match(courses, /change=backlog&amp;code=/);
});

test("view-only mode offers no change links", async () => {
  const body = await get({ student: student.student_id }, READ_ONLY_PORT);
  assert.doesNotMatch(body, /change=|\?edit=/);
});

// ---------------------------------------------------------------- change side panel
const dialog = (body) => body.match(/<aside class="drawer" role="dialog"[\s\S]*?<\/aside>/)?.[0];

test("a change link opens that one form beside the student", async () => {
  for (const kind of ["year_term", "cpi", "completed", "backlog", "clear_backlog", "current", "evidence", "goal", "hours"]) {
    const body = await get({ student: student.student_id, change: kind });
    assert.ok(section(body, "profile"), kind);
    const panel = dialog(body);
    assert.ok(panel, kind);
    assert.deepEqual([...panel.matchAll(/name="kind" value="(\w+)"/g)].map((m) => m[1]), [kind]);
    assert.match(panel, /action="\/edit"/);
  }
});

test("a course code in the link fills the form, and is shown as text", async () => {
  assert.match(dialog(await get({ student: student.student_id, change: "completed", code: "CHE999" })), /name="code"[^>]*value="CHE999"/);
  const hostile = dialog(await get({ student: student.student_id, change: "completed", code: '"><script>x()</script>' }));
  assert.doesNotMatch(hostile, /<script>/);
});

test("an unknown change, or view-only mode, opens no panel", async () => {
  assert.equal(dialog(await get({ student: student.student_id, change: "nonsense" })), undefined);
  assert.equal(dialog(await get({ student: student.student_id, change: "__proto__" })), undefined);
  assert.equal(dialog(await get({ student: student.student_id, change: "cpi" }, READ_ONLY_PORT)), undefined);
});

// ---------------------------------------------------------------- what changed (no database needed)
const view = (extra) => changedView({ title: "Saved for S1", student: "S1", outcome: { status: "done", detail: "" }, back: "?student=S1", ...extra });
const diff = { courses_added: [{ code: "CHE312", term: "2027-ODD" }], courses_removed: [{ code: "CHE313", term: "2027-ODD" }],
  courses_moved: [{ code: "CHE314", from_term: "2027-EVEN", to_term: "2027-ODD" }], blocks_created: [{ title: "Drill <b>1</b>", time: "2027-02-01T18:00" }],
  blocks_moved: [], blocks_cancelled: [], weekly_minutes_delta: {} };

test("an applied change lists courses added, removed and moved, with their terms", () => {
  const html = view({ diff });
  for (const part of [/Planned again\./, /Added[\s\S]*CHE312[\s\S]*2027-ODD/, /Removed[\s\S]*CHE313/, /Moved[\s\S]*CHE314[\s\S]*2027-EVEN[\s\S]*2027-ODD/]) assert.match(html, part);
  assert.match(html, /Drill &lt;b&gt;1&lt;\/b&gt;/);
});

test("no change, or no list of changes, is said in words", () => {
  const empty = view({ diff: { courses_added: [], courses_removed: [], courses_moved: [], blocks_created: [], blocks_moved: [], blocks_cancelled: [] } });
  assert.match(empty, /No courses or study blocks changed\./);
  const missing = view({});
  assert.doesNotMatch(missing, /undefined|No courses or study blocks changed/);
});

test("every other outcome says what happened and shows no plan changes", () => {
  const cases = { plan_rejected: /plan was not updated[\s\S]*below the minimum/, restart_needed: /Restart needed[\s\S]*below the minimum/,
    pending: /Waiting to be sent[\s\S]*below the minimum/, failed: /Not applied[\s\S]*below the minimum/ };
  for (const [status, words] of Object.entries(cases)) {
    const html = view({ outcome: { status, detail: "below the minimum" }, diff });
    assert.match(html, words, status);
    assert.doesNotMatch(html, /Planned again|CHE312|undefined/, status);
  }
  const refused = changedView({ title: "Not saved", outcome: { status: "not_saved", detail: "unknown course <x>" }, back: "?" });
  assert.match(refused, /Not saved[\s\S]*unknown course &lt;x&gt;/);
});

test("the check step compares Now and After", () => {
  const html = checkView({ title: "Check the change for S1", now: [["CPI", 7.8]], after: [["cpi", 8.5]], note: "x", fields: new URLSearchParams({ kind: "cpi", student: "S1" }), back: "?student=S1" });
  assert.match(html, />Now<[\s\S]*7\.8[\s\S]*>After<[\s\S]*8\.5/);
  assert.match(html, /name="apply" value="1"/);
});

// ---------------------------------------------------------------- courses, coverage, reset
test("the catalogue can be searched and each row opens its edit form", async () => {
  const [course] = await q("select code, dept from kb.course where invalid_at is null order by code limit 1");
  const body = await get({ page: "courses", q: course.code });
  assert.match(body, new RegExp(`<tr data-row data-href="\\?edit_course=${course.code}"`));
  assert.match(body, /href="\?page=add_course"[^>]*>Add a course</);
  assert.match(await get({ page: "courses", q: "zzzz-none" }), /No rows to show\./);
  const [{ n }] = await q("select count(*)::int n from kb.course where invalid_at is null and dept=$1", [course.dept]);
  assert.match(await get({ page: "courses", dept: course.dept }), new RegExp(`${n} courses`));
  assert.equal((await get({ page: "courses", p: "-5", dept: "' or 1=1" })).includes("could not be built"), false);
  assert.doesNotMatch(await get({ page: "courses" }, READ_ONLY_PORT), /edit_course=|add_course/);
});

test("coverage is a card per measure with a bar and a verdict", async () => {
  const body = await get({ page: "coverage" });
  assert.match(body, /class="card stat"[\s\S]*?data-measure="skills"[\s\S]*?class="bar/);
  assert.match(body, />(Below|Meets|Above) target</);
});

test("reset is one card with its confirmation", async () => {
  const body = await get({ page: "reset" });
  if (body.includes("No base is saved")) return;
  assert.match(body, /class="card[^"]*"[\s\S]*name="confirm"[\s\S]*class="danger"/);
});

test("the app's own sentences about the change are listed, as text", () => {
  const html = view({ diff: { ...diff, explanations: ["Added CHE312 (Heat <i>Transfer</i>) in 2027-ODD."] } });
  assert.match(html, /In the app&#39;s words|In the app's words/);
  assert.match(html, /Added CHE312 \(Heat &lt;i&gt;Transfer&lt;\/i&gt;\)/);
});

test("a result page has its own way back and no stray second one", async () => {
  const here = `http://127.0.0.1:${PORT}`;
  // An unknown kind of edit is refused before anything is read or written.
  const response = await fetch(`${here}/edit`, { method: "POST", headers: { origin: here, "content-type": "application/x-www-form-urlencoded" }, body: "kind=nonsense&student=x&apply=1" });
  const body = await response.text();
  assert.match(body, /Not saved/);
  assert.doesNotMatch(body, /<p><a href="\/\?">Students<\/a><\/p>/);
});

// ---------------------------------------------------------------- mastery bars
test("each mastery bar and its figure sit in one fixed-width unit, so they line up", async () => {
  const [row] = await q("select student_id from student.v_mastery where p_mastery is not null order by 1 limit 1");
  if (!row) return;
  assert.match(section(await get({ student: row.student_id }), "mastery"), /<span class="meter"><span class="bar"><i style="width:\d+%"><\/i><\/span><span class="pct">\d+%<\/span><\/span>/);
});

// ---------------------------------------------------------------- saved but not planned, and undo
test("a rejected plan says the change is saved, shows it, and offers the way back", () => {
  const html = view({ outcome: { status: "plan_rejected", detail: "below the minimum" }, saved: [["CHE213", "backlog", null]], undo: { href: "?student=S1&amp;change=backlog", text: "Put the backlog back" } });
  assert.match(html, /class="banner warn"/);
  assert.match(html, /Your change is saved/);
  assert.match(html, /What was saved[\s\S]*CHE213[\s\S]*backlog/);
  assert.match(html, /href="\?student=S1&amp;change=backlog"[^>]*>Put the backlog back</);
});

test("nothing saved means no saved list and no undo", () => {
  const html = view({ outcome: { status: "not_saved", detail: "refused" } });
  assert.doesNotMatch(html, /What was saved|Your change is saved/);
});

test("undo is offered only where a form can put the old value back", () => {
  const at = (kind, changed) => undoFor(kind, changed, "S1")?.href.replaceAll("&amp;", "&") ?? null;
  assert.equal(at("clear_backlog", { CHE213: [{ status: "backlog", grade: "", term: "2026-ODD" }, null] }), "?student=S1&change=backlog&code=CHE213&term=2026-ODD");
  assert.equal(at("backlog", { CHE213: [null, { status: "backlog" }] }), "?student=S1&change=clear_backlog&code=CHE213");
  assert.equal(at("backlog", { CHE213: [{ status: "current" }, { status: "backlog" }] }), null);
  assert.equal(at("cpi", { cpi: [6.4, 8] }), "?student=S1&change=cpi&value=6.4");
  assert.equal(at("hours", { hours_per_week: [7, 8] }), "?student=S1&change=hours&value=7");
  assert.equal(at("hours", { hours_per_week: [null, 8] }), null);
  assert.equal(at("current", { current_courses: [["CHE212", "CHE213"], ["CHE212"]] }), "?student=S1&change=current&value=CHE212%2C+CHE213");
  assert.equal(at("year_term", { current_year: [3, 4], current_term: ["2027-EVEN", "2027-ODD"] }), "?student=S1&change=year_term&year=3&term=2027-EVEN");
  for (const kind of ["completed", "evidence", "goal"]) assert.equal(at(kind, { x: [null, 1] }), null, kind);
});

test("an undo link fills the form with the old values", async () => {
  const form = async (extra) => dialog(await get({ student: student.student_id, ...extra }));
  assert.match(await form({ change: "backlog", code: "CHE999", term: "2025-ODD" }), /name="term"[^>]*value="2025-ODD"/);
  assert.match(await form({ change: "cpi", value: "5.5" }), /name="cpi"[^>]*value="5\.5"/);
  assert.match(await form({ change: "hours", value: "11" }), /name="hours"[^>]*value="11"/);
  assert.match(await form({ change: "current", value: "AAA111, BBB222" }), /name="codes"[^>]*value="AAA111, BBB222"/);
  assert.match(await form({ change: "year_term", year: "2", term: "2025-EVEN" }), /name="year"[^>]*value="2"[\s\S]*name="term"[^>]*value="2025-EVEN"/);
});

test("a passed course or a backlog can be added from the student page even with none listed", async () => {
  const courses = section(await get({ student: student.student_id }), "courses");
  assert.match(courses, /change=completed"[^>]*>Add a passed course</);
  assert.match(courses, /change=backlog"[^>]*>Add a backlog</);
});

// ---------------------------------------------------------------- map
test("the map has full screen and reset layout, and each schema box can be picked up", async () => {
  const body = await get({ page: "map" });
  assert.match(body, /<button type="button" id="full"[^>]*>Full screen</);
  assert.match(body, /<button type="button" id="unmove"[^>]*>Reset layout</);
  for (const schema of ["student", "kb"]) assert.match(body, new RegExp(`<g class="frame" data-schema="${schema}"`), schema);
  assert.match(body, /function zoomFactor\(/);
});

test("zoom follows how far you scroll, and one jolt cannot jump", () => {
  const small = zoomFactor(4, 0, false), notch = zoomFactor(100, 0, false);
  assert.ok(small > 1 && small < 1.01, String(small));
  assert.ok(notch > 1.05 && notch <= 1.2, String(notch));
  assert.ok(zoomFactor(-100, 0, false) < 1);
  assert.ok(zoomFactor(5000, 0, false) <= 1.2 && zoomFactor(-5000, 0, false) >= 1 / 1.2);
  assert.ok(zoomFactor(4, 0, true) > small, "a pinch moves more than a scroll of the same size");
  assert.ok(zoomFactor(3, 1, false) > zoomFactor(3, 0, false), "line steps count as more than pixels");
});
