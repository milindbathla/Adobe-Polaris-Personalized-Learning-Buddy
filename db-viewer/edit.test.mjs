// Editing, with a stand-in for the app's gateway and a throwaway copy of the saved base, dropped afterwards.
// Needs a saved base. Run: node --env-file=<.env with DATABASE_URL> --test edit.test.mjs
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import pg from "pg";
import connectionString from "pg-connection-string";

const NAME = `viewer_test_edit_${process.pid}`;
const PORT = 4180;
const here = `http://127.0.0.1:${PORT}`;
const parsed = connectionString.parse(process.env.DATABASE_URL);
const config = (database) => ({ host: parsed.host, port: parsed.port || undefined, user: parsed.user, password: parsed.password || undefined, database });
const url = parsed.host.startsWith("/")
  ? `postgresql://${parsed.user}@/${NAME}?host=${encodeURIComponent(parsed.host)}`
  : `postgresql://${parsed.user}:${encodeURIComponent(parsed.password)}@${parsed.host}:${parsed.port || 5432}/${NAME}`;

let server, gateway, db, student, course;
const folder = fs.mkdtempSync(path.join(os.tmpdir(), "viewer-changes-"));
const record = path.join(folder, "changes.jsonl");
const recorded = () => (fs.existsSync(record) ? fs.readFileSync(record, "utf8").trim().split("\n").filter(Boolean).map((l) => JSON.parse(l)) : []);
const calls = [];
let answer = () => [200, { ok: true, result: { committed: true } }];

const admin = async (sql) => {
  const client = new pg.Client(config("postgres"));
  await client.connect();
  try { await client.query(sql); } finally { await client.end(); }
};
const q = async (sql, args) => (await db.query(sql, args)).rows;
const get = async (query) => (await fetch(`${here}/?${new URLSearchParams(query)}`)).text();
const post = async (fields, origin = here) => {
  const response = await fetch(`${here}/edit`, { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded", ...(origin ? { origin } : {}) }, body: new URLSearchParams(fields) });
  return { status: response.status, body: await response.text() };
};

before(async () => {
  await admin(`drop database if exists "${NAME}" with (force)`);
  await admin(`create database "${NAME}" template "${parsed.database}_base" strategy file_copy`);
  db = new pg.Client(config(NAME));
  await db.connect();
  [student] = await q("select student_id from student.course_record where invalid_at is null group by 1 order by count(*) desc, 1 limit 1");
  [course] = await q(`select c.code, c.title, c.credits, c.version from kb.course c where c.invalid_at is null and c.credits is not null
    and exists (select 1 from student.course_record r where r.code=c.code and r.invalid_at is null and r.status <> 'completed')
    order by exists (select 1 from student.engine_doc d where d.part='plans' and d.invalid_at is null and d.doc::text like '%"' || c.code || '"%'
      and not exists (select 1 from student.course_record r where r.student_id=d.student_id and r.code=c.code and r.invalid_at is null)) desc, 1 limit 1`);
  gateway = http.createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    const call = { path: req.url, key: req.headers["x-api-key"], agent: req.headers["x-agent-name"], ...JSON.parse(body) };
    calls.push(call);
    const [status, reply] = answer(call);
    res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(reply));
  });
  await new Promise((ok) => gateway.listen(0, "127.0.0.1", ok));
  server = spawn("node", [fileURLToPath(new URL("server.mjs", import.meta.url))], { stdio: ["ignore", "pipe", "inherit"],
    env: { ...process.env, DATABASE_URL: url, PORT: String(PORT), AGENT_API_KEY: "test-key", GATEWAY_URL: `http://127.0.0.1:${gateway.address().port}`, CHANGES_FILE: record, REPROCESS_URL: "" } });
  await new Promise((ok, fail) => { server.stdout.once("data", ok); server.once("exit", (code) => fail(new Error(`viewer exited ${code}`))); });
});
after(async () => {
  server?.kill();
  gateway?.close();
  await db?.end();
  fs.rmSync(folder, { recursive: true, force: true });
  await admin(`drop database if exists "${NAME}" with (force)`);
});

test("the student page links to an edit page with every form", async () => {
  assert.match(await get({ student: student.student_id }), /\?edit=/);
  const body = await get({ edit: student.student_id });
  for (const kind of ["year_term", "cpi", "completed", "backlog", "clear_backlog", "current", "evidence", "goal", "hours"]) assert.match(body, new RegExp(`name="kind" value="${kind}"`), kind);
  assert.doesNotMatch(body, /test-key/);
});

test("an edit is previewed first and only applied on confirmation", async () => {
  calls.length = 0;
  const fields = { kind: "cpi", student: student.student_id, cpi: "8.5" };
  const preview = await post(fields);
  assert.match(preview.body, /name="apply"/);
  assert.match(preview.body, /8\.5/);
  assert.equal(calls.length, 0);
  assert.match((await post({ ...fields, apply: "1" })).body, /Saved/);
  assert.deepEqual(calls.map((c) => [c.path, c.tool, c.arguments, c.key, c.agent]),
    [["/api/agent/execute", "recommendation.update_record", { student_id: student.student_id, cpi: 8.5 }, "test-key", "db-viewer"]]);
});

test("each form sends the matching app function", async () => {
  const id = student.student_id;
  const cases = [
    [{ kind: "completed", code: "abc101", grade: "A", term: "2026-ODD" }, "recommendation.update_record", { completed: [{ code: "ABC101", grade: "A", term: "2026-ODD" }] }],
    [{ kind: "backlog", code: "ABC101", term: "2026-ODD" }, "recommendation.update_record", { backlogs: [{ code: "ABC101", failed_term: "2026-ODD" }] }],
    [{ kind: "clear_backlog", code: "ABC101" }, "recommendation.update_record", { clear_backlogs: ["ABC101"] }],
    [{ kind: "current", codes: "abc101, DEF202" }, "recommendation.update_record", { current_courses: ["ABC101", "DEF202"] }],
    [{ kind: "evidence", skill: "sk_x", correct: "7", total: "10" }, "recommendation.record_evidence", { evidence: [{ skill_id: "sk_x", correct: 7, total: 10 }], source: "admin" }],
    [{ kind: "goal", profile: "g_gate_che", goal_id: "G9", target_date: "" }, "recommendation.switch_goal", { new_profile_ref: "g_gate_che", new_goal_id: "G9" }],
    [{ kind: "hours", hours: "12" }, "recommendation.update_preferences", { patch: { hours_per_week: 12 } }],
  ];
  for (const [fields, tool, args] of cases) {
    calls.length = 0;
    await post({ ...fields, student: id, apply: "1" });
    assert.deepEqual([calls[0]?.tool, calls[0]?.arguments], [tool, { student_id: id, ...args }], fields.kind);
  }
});

test("bad input is stopped before the app is called, and the app's refusal is shown as given", async () => {
  calls.length = 0;
  for (const fields of [{ kind: "cpi", cpi: "" }, { kind: "cpi", cpi: "abc" }, { kind: "evidence", skill: "sk_x", correct: "", total: "10" }, { kind: "nonsense" }])
    assert.match((await post({ ...fields, student: student.student_id, apply: "1" })).body, /Not saved/, JSON.stringify(fields));
  assert.equal(calls.length, 0);
  answer = () => [400, { ok: false, error: "UNKNOWN_ID", message: "unknown course codes ['ZZZ999']" }];
  const { body } = await post({ kind: "clear_backlog", code: "ZZZ999", student: student.student_id, apply: "1" });
  assert.match(body, /Not saved/);
  assert.match(body, /unknown course codes \['ZZZ999'\]/);
  answer = () => [200, { ok: true, result: { committed: true } }];
});

test("editing needs a POST from the viewer itself", async () => {
  calls.length = 0;
  const fields = { kind: "cpi", student: student.student_id, cpi: "9", apply: "1" };
  assert.equal((await post(fields, "http://evil.example")).status, 403);
  assert.equal((await post(fields, "")).status, 403);
  await fetch(`${here}/edit?${new URLSearchParams(fields)}`);
  assert.equal(calls.length, 0);
});

test("evidence saved for a student is visible on their page", async () => {
  const [doc] = await q("select student_id, doc->'evidence'->0 first from student.engine_doc where part='mastery' and invalid_at is null and jsonb_array_length(coalesce(doc->'evidence','[]')) > 0 order by 1 limit 1");
  if (!doc) return;
  const body = await get({ student: doc.student_id });
  const html = body.match(/<section id="evidence">([\s\S]*?)<\/section>/)?.[1] ?? "";
  assert.ok(html.includes(doc.first.skill_id ?? doc.first.topic_id));
});

test("a course edit changes the course, keeps history and replans the affected students", async () => {
  calls.length = 0;
  const fields = { kind: "course", code: course.code, title: `${course.title} (edited)`, credits: String(course.credits + 1) };
  assert.match(await get({ edit_course: course.code }), /name="title"/);
  const preview = await post(fields);
  assert.match(preview.body, /student/);
  assert.equal((await q("select version from kb.course where code=$1", [course.code]))[0].version, course.version);
  assert.match((await post({ ...fields, apply: "1" })).body, /Saved/);
  const [row] = await q("select title, credits, version, origin from kb.course where code=$1", [course.code]);
  assert.deepEqual(row, { title: fields.title, credits: course.credits + 1, version: course.version + 1, origin: "admin" });
  assert.ok((await q("select 1 from kb.course_history where code=$1", [course.code])).length);
  // Students with the course on record, or in the semester plan that is current for them.
  const records = (await q("select student_id from student.course_record where code=$1 and invalid_at is null", [course.code])).map((r) => r.student_id);
  const planned = (await q("select student_id, doc from student.engine_doc where part='plans' and invalid_at is null"))
    .filter(({ doc }) => JSON.stringify(doc.plans.find((p) => p.plan_version === doc.current_plan_version)?.semester_plan ?? null).includes(`"${course.code}"`)).map((r) => r.student_id);
  const affected = [...new Set([...records, ...planned])].sort();
  // The app re-reads the catalogue when it changes (D98), so the affected students are planned at once.
  const replans = affected.map((id) => ["recommendation.replan", id, "profile.changed"]);
  assert.deepEqual(calls.map((c) => [c.tool, c.arguments.student_id, c.arguments.event]), replans);
  const { change, reply } = recorded().at(-1);
  assert.deepEqual([change.event_type, change.student_id, change.source], ["kb.rebuilt", null, "db-viewer"]);
  assert.deepEqual(change.payload.affected_students, affected);
  assert.deepEqual(change.payload.changed.credits, [course.credits, course.credits + 1]);
  assert.equal(reply.status, "done");
  assert.doesNotMatch(await get({ page: "changes" }), new RegExp(`name="event_id" value="${change.event_id}"`), "a finished change offers no Send again");
  // Sending it again (the endpoint the button posts to) plans the affected students again.
  calls.length = 0;
  const resend = await fetch(`${here}/resend`, { method: "POST", redirect: "manual", headers: { origin: here, "content-type": "application/x-www-form-urlencoded" }, body: new URLSearchParams({ event_id: change.event_id }) });
  assert.equal(resend.status, 303, "redirected, so a refresh cannot send it twice");
  assert.equal(resend.headers.get("location"), "/?page=changes");
  assert.deepEqual(calls.map((c) => [c.tool, c.arguments.student_id, c.arguments.event]), affected.map((id) => ["recommendation.replan", id, "profile.changed"]));
  assert.equal(recorded().at(-1).reply.status, "done");
  assert.equal((await fetch(`${here}/resend`, { method: "POST", headers: { origin: "http://evil.example" }, body: "" })).status, 403);
  assert.match((await post({ ...fields, credits: "-1", apply: "1" })).body, /Not saved/);
});

test("year and term are saved to the student, with history, and the student is planned again", async () => {
  calls.length = 0;
  const [before] = await q("select current_year, version from student.student where student_id=$1", [student.student_id]);
  const year = before.current_year === 4 ? 3 : 4;
  const fields = { kind: "year_term", student: student.student_id, year: String(year), term: "2027-odd" };
  assert.match((await post(fields)).body, /name="apply"/);
  assert.equal((await q("select version from student.student where student_id=$1", [student.student_id]))[0].version, before.version);
  assert.match((await post({ ...fields, apply: "1" })).body, /Saved/);
  const [row] = await q("select current_year, current_term, origin, version from student.student where student_id=$1", [student.student_id]);
  assert.deepEqual(row, { current_year: year, current_term: "2027-ODD", origin: "admin", version: before.version + 1 });
  assert.ok((await q("select 1 from student.student_history where student_id=$1", [student.student_id])).length);
  assert.deepEqual(calls.map((c) => [c.tool, c.arguments]), [["recommendation.replan", { student_id: student.student_id, event: "profile.changed" }]]);
  for (const bad of [{ year: "0" }, { year: "11" }, { term: "next term" }])
    assert.match((await post({ ...fields, ...bad, apply: "1" })).body, /Not saved/, JSON.stringify(bad));
});

test("a new course goes through the app: proposal, the model's skills at check, reason and confirmation, then the affected students are planned", async () => {
  // The app's side (backend/app/ingest/new_course.py) has its own tests; here the gateway is the stand-in.
  const options = { departments: ["CHE", "CSE"], programmes: [{ id: "BTECH_CHE", name: "B.Tech in Chemical Engineering" }],
    skills: [{ id: "cs_heat", name: "Heat transfer", courses: 3 }], categories: ["DE", "OE", "HSS", "DC", "IC", "ESO"],
    terms: { ODD: { term: "2026-27-I", term_alias: "2026-ODD" } }, settings: { max_credits: 30 } };
  const preview = { code: "ZZZ901", warnings: ["BTECH_CHE now requires ZZZ901 in semester 5"], pending_prereqs: [],
    course: { title: "Viewer test course", dept: "CHE", credits: 9, type: "DC", offered_in: ["ODD"], prereq_expr: null, slot_for: { BTECH_CHE: "DC" },
      template_semesters: { BTECH_CHE: 5 }, earliest_semester: 5 }, offerings: [], prerequisites: [],
    topics: [{ id: "ZZZ901-T01", title: "Heat", skill_id: "cs_heat", weight: 1 }], new_skills: [], skills: [],
    programmes: [{ id: "BTECH_CHE", total_before: 394, total_after: 403, slot: "DC", semester: 5 }],
    rows: { "kb.catalogue_course": 1, "kb.course": 1, "kb.topic": 1, "kb.offering": 0 }, affected_students: [student.student_id], saved: false };
  const byTool = { "kb.course_options": options, "kb.preview_course": preview, "kb.add_course": { ...preview, saved: true, run: { run_id: 7 } },
    "kb.propose_course": { topics: [{ title: "Heat transfer", skill_id: "cs_heat", score: 0.71, subtopics: ["conduction", "convection"] }], used_model: false, notes: [] },
    "kb.map_topic_skills": { topics: [{ title: "Heat", subtopics: ["conduction", "convection"], skill_id: "cs_heat", new_skill: null, score: 0.8, source: "model" }], used_model: true, notes: [] },
    "recommendation.replan": { committed: true } };
  answer = (call) => [200, { ok: true, result: byTool[call.tool] }];
  try {
    const form = await get({ page: "add_course" });
    assert.match(form, /name="kind" value="new_course"/);
    assert.deepEqual([...form.match(/<select name="category">(.*?)<\/select>/)[1].matchAll(/value="([^"]+)"/g)].map((m) => m[1]), options.categories);
    assert.match(form, /name="req_BTECH_CHE"/);
    assert.match(form, /name="hard_prereqs"/);
    assert.match(form, /name="soft_prereqs"/);
    assert.match(form, /name="anti_reqs"/);
    // the model maps topics to skills, so the form has no skill columns (to-do mx83gejahk55)
    assert.doesNotMatch(form, /name="t\d+_(skill|new)"|Skill it builds/);
    const fields = { kind: "new_course", code: "zzz901", title: "Viewer test course", dept: "CHE", category: "DC", credits: "9", odd: "on",
      req_BTECH_CHE: "on", sem_BTECH_CHE: "5", topic_rows: "1", t0_title: "Heat" };

    const proposed = (await post({ ...fields, action: "propose", syllabus: "Heat: conduction, convection." })).body;
    assert.match(proposed, /1 topics proposed/);
    assert.match(proposed, /name="t0_title" value="Heat transfer"/);
    assert.match(proposed, /name="code"[^>]*value="zzz901"/, "the other answers are kept");

    calls.length = 0;
    const check = (await post(fields)).body;
    assert.match(check, /Check the new course ZZZ901[\s\S]*BTECH_CHE now requires[\s\S]*will be planned again/);
    assert.match(check, /name="reason"[\s\S]*Type <b>ZZZ901<\/b> to confirm/);
    assert.match(check, /cs_heat <small>· chosen by the model<\/small>/);
    assert.match(check, /<input type="hidden" name="t0_skill" value="cs_heat">/, "the mapping shown is the one Apply saves");
    assert.deepEqual(calls.find((c) => c.tool === "kb.map_topic_skills").arguments,
      { topics: [{ title: "Heat" }], title: "Viewer test course" });
    const { draft } = calls.find((c) => c.tool === "kb.preview_course").arguments;
    assert.deepEqual([draft.code, draft.category, draft.credits, draft.offered, draft.required_by, draft.topics],
      ["zzz901", "DC", 9, ["ODD"], [{ programme_id: "BTECH_CHE", semester: 5 }], [{ title: "Heat", skill_id: "cs_heat", study_hours: 90 }]]);

    calls.length = 0;
    const checked = { ...fields, t0_skill: "cs_heat" };
    assert.match((await post({ ...checked, apply: "1" })).body, /Not saved[\s\S]*reason is required/);
    assert.match((await post({ ...checked, apply: "1", reason: "new core course" })).body, /type ZZZ901 to confirm/);
    assert.equal(calls.filter((c) => c.tool === "kb.add_course").length, 0, "nothing is added without the reason and the typed code");

    const saved = (await post({ ...checked, apply: "1", reason: "new core course", confirm: "zzz901" })).body;
    assert.match(saved, /Saved ZZZ901[\s\S]*reindex=7/);
    const add = calls.find((c) => c.tool === "kb.add_course").arguments;
    assert.deepEqual([add.reason, add.actor], ["new core course", "db-viewer"]);
    assert.deepEqual(add.draft.topics, [{ title: "Heat", skill_id: "cs_heat", study_hours: 90 }]);
    assert.equal(calls.filter((c) => c.tool === "kb.map_topic_skills").length, 0, "Apply does not ask the model again");
    assert.deepEqual(calls.filter((c) => c.tool === "recommendation.replan").map((c) => c.arguments), [{ student_id: student.student_id, event: "profile.changed" }]);
    const { change } = recorded().at(-1);
    assert.deepEqual([change.event_type, change.payload.key, change.payload.affected_students], ["kb.rebuilt", { code: "ZZZ901" }, [student.student_id]]);

    // the app's refusal is shown reason by reason, on the form with the answers kept
    answer = (call) => (call.tool === "kb.preview_course"
      ? [400, { ok: false, error: "INVALID_ARGUMENTS", message: "ZZZ901 already exists in kb.course; unknown department NOPE" }]
      : [200, { ok: true, result: byTool[call.tool] }]);
    const refused = (await post(fields)).body;
    assert.match(refused, /Not saved[\s\S]*<li>ZZZ901 already exists in kb.course<\/li><li>unknown department NOPE<\/li>/);
    assert.match(refused, /name="title"[^>]*value="Viewer test course"/);
  } finally {
    answer = () => [200, { ok: true, result: { committed: true } }];
  }
});

test("when the app rejects the new plan, the page says so instead of claiming success", async () => {
  const refused = { committed: false, validation_ok: false, validation: [{ message: "carries 21 credits, below the minimum" }, { message: "second" }] };
  for (const result of [refused, { replan: refused }]) {
    answer = () => [200, { ok: true, result }];
    for (const fields of [{ kind: "year_term", student: student.student_id, year: "3", term: "2027-ODD" }, { kind: "hours", student: student.student_id, hours: "10" }]) {
      const { body } = await post({ ...fields, apply: "1" });
      assert.match(body, /plan was not updated/, fields.kind);
      assert.match(body, /below the minimum/, fields.kind);
      assert.doesNotMatch(body, /Planned again/, fields.kind);
    }
  }
  answer = () => [200, { ok: true, result: { committed: true } }];
});

test("every kind of edit announces one change with its type, student and old and new values", async () => {
  const id = student.student_id;
  const [{ cpi }] = await q("select cpi from student.student where student_id=$1", [id]);
  const cases = [
    [{ kind: "cpi", cpi: "8.1" }, "profile.changed", "cpi"],
    [{ kind: "completed", code: "ABC101", grade: "A", term: "2026-ODD" }, "profile.changed", "ABC101"],
    [{ kind: "backlog", code: "ABC101", term: "2026-ODD" }, "profile.changed", "ABC101"],
    [{ kind: "clear_backlog", code: "ABC101" }, "profile.changed", "ABC101"],
    [{ kind: "current", codes: "ABC101" }, "profile.changed", "current_courses"],
    [{ kind: "evidence", skill: "sk_x", correct: "1", total: "2" }, "evidence.recorded", "evidence"],
    [{ kind: "goal", profile: "g_gate_che", goal_id: "G9" }, "goal.changed", "goal"],
    [{ kind: "hours", hours: "12" }, "preferences.changed", "hours_per_week"],
    [{ kind: "year_term", year: "3", term: "2027-ODD" }, "profile.changed", "current_year"],
  ];
  for (const [fields, type, name] of cases) {
    const before = recorded().length;
    calls.length = 0;
    await post({ ...fields, student: id, apply: "1" });
    const added = recorded().slice(before);
    assert.equal(added.length, 1, fields.kind);
    const { change, reply } = added[0];
    assert.deepEqual([change.event_type, change.student_id, change.payload.affected_students], [type, id, [id]], fields.kind);
    assert.match(change.event_id, /^evt_/);
    assert.equal(change.payload.changed[name].length, 2, `${fields.kind}: old and new`);
    assert.equal(reply.status, "done", fields.kind);
    assert.equal(calls.length, 1, `${fields.kind}: the app is asked once, not planned twice`);
  }
  assert.deepEqual(recorded().find((e) => e.change.payload.changed.cpi && e.change.payload.changed.cpi[1] === 8.1).change.payload.changed.cpi, [cpi, 8.1]);
});

test("a buddy on REPROCESS_URL gets each change once, and a failure can be sent again", async () => {
  const received = [];
  let status = 200;
  const buddy = http.createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    received.push({ path: req.url, key: req.headers["x-api-key"], change: JSON.parse(body) });
    res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify({ status: "done", detail: "the buddy replanned" }));
  });
  await new Promise((ok) => buddy.listen(0, "127.0.0.1", ok));
  const start = async (port, address) => {
    const child = spawn("node", [fileURLToPath(new URL("server.mjs", import.meta.url))], { stdio: ["ignore", "pipe", "inherit"],
      env: { ...process.env, DATABASE_URL: url, PORT: String(port), AGENT_API_KEY: "test-key", GATEWAY_URL: `http://127.0.0.1:${gateway.address().port}`, CHANGES_FILE: record, REPROCESS_URL: address, REPROCESS_KEY: "buddy-key" } });
    await new Promise((ok, fail) => { child.stdout.once("data", ok); child.once("exit", (code) => fail(new Error(`viewer exited ${code}`))); });
    return child;
  };
  const send = async (port, route, fields) => (await fetch(`http://127.0.0.1:${port}/${route}`, { method: "POST", headers: { origin: `http://127.0.0.1:${port}`, "content-type": "application/x-www-form-urlencoded" }, body: new URLSearchParams(fields) })).text();
  const edit = { kind: "year_term", student: student.student_id, year: "3", term: "2028-ODD", apply: "1" };
  let child, remote;
  try {
    child = await start(PORT + 1, `http://127.0.0.1:${buddy.address().port}/api/events`);
    calls.length = 0;
    assert.match(await send(PORT + 1, "edit", edit), /the buddy replanned|Planned again/);
    assert.deepEqual(received.map((r) => [r.path, r.key, r.change.event_type]), [["/api/events", "buddy-key", "profile.changed"]]);
    assert.equal(calls.length, 0, "the buddy does the replanning, not the built-in handler");
    status = 500;
    assert.match(await send(PORT + 1, "edit", { ...edit, term: "2029-ODD" }), /Waiting to be sent/);
    assert.equal((await q("select current_term from student.student where student_id=$1", [student.student_id]))[0].current_term, "2029-ODD", "the edit stays saved");
    const pending = recorded().at(-1);
    assert.equal(pending.reply.status, "pending");
    status = 200;
    await send(PORT + 1, "resend", { event_id: pending.change.event_id });
    assert.deepEqual([recorded().at(-1).change.event_id, recorded().at(-1).reply.status], [pending.change.event_id, "done"]);
    assert.equal(received.at(-1).change.event_id, pending.change.event_id);
    const count = received.length;
    remote = await start(PORT + 2, "http://buddy.example.com/api/events");
    assert.match(await send(PORT + 2, "edit", { ...edit, term: "2027-ODD" }), /local address/);
    assert.equal(received.length, count);
  } finally {
    child?.kill();
    remote?.kill();
    buddy.close();
  }
});

test("a change carries what the app already planned, so the buddy does not plan twice", async () => {
  const { makeChange } = await import("./reprocess.mjs");
  const saved = makeChange({ type: "goal.changed", student: "S1", table: "student", key: { student_id: "S1" }, changed: {},
    applied: { replan: { committed: false, plan_version: 4, validation: [{ message: "too few credits" }] } } });
  assert.equal(saved.payload.already_replanned, true);
  assert.deepEqual(saved.payload.replanned, { status: "plan_rejected", detail: "too few credits", plan_version: 4 });
  const plain = makeChange({ type: "profile.changed", student: "S1", table: "student.student", key: {}, changed: {} });
  assert.deepEqual([plain.payload.already_replanned, plain.payload.replanned], [false, null]);
});
