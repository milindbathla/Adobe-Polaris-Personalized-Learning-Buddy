// Reads a local database only. Expected values are queried here, so the tests survive new data.
// Run: node --env-file=<path to .env with DATABASE_URL> --test viewer.test.mjs
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { request } from "node:http";
import { fileURLToPath } from "node:url";
import pg from "pg";
import { assertLocal } from "./db.mjs";

const PORT = 4177;
let server, db;
const q = async (sql, args) => (await db.query(sql, args)).rows;
const get = async (params = {}) => {
  const r = await fetch(`http://127.0.0.1:${PORT}/?${new URLSearchParams(params)}`);
  return { status: r.status, body: await r.text() };
};
const section = (body, id) => body.match(new RegExp(`<section id="${id}">([\\s\\S]*?)</section>`))?.[1];
const bodyRows = (html) => [...(html ?? "").matchAll(/<tr data-row[^>]*>/g)].length;
const hrefs = (html) => [...(html ?? "").matchAll(/(?:data-)?href="\?([^"]*)"/g)].map((m) => new URLSearchParams(m[1].replaceAll("&amp;", "&")));
const decode = (s) => s.replaceAll("&quot;", '"').replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&amp;", "&");
const fingerprint = async () => (await q(`select md5(string_agg(x, '|' order by x)) f from (
  select format('col %s.%s.%s %s', table_schema, table_name, column_name, data_type) x from information_schema.columns
  union all select 'idx ' || indexdef from pg_indexes
  union all select 'trg ' || pg_get_triggerdef(oid) from pg_trigger where not tgisinternal
  union all select 'con ' || conrelid::regclass || pg_get_constraintdef(oid) from pg_constraint
  union all select 'fn ' || oid::regprocedure from pg_proc
  union all select 'rel ' || oid::regclass || coalesce(relacl::text, '') from pg_class
  union all select 'role ' || rolname from pg_roles) s`))[0].f;
let schemaBefore;

before(async () => {
  assertLocal(process.env.DATABASE_URL);
  db = new pg.Client({ connectionString: process.env.DATABASE_URL });
  await db.connect();
  schemaBefore = await fingerprint();
  server = spawn("node", [fileURLToPath(new URL("server.mjs", import.meta.url))], { env: { ...process.env, PORT: String(PORT) }, stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((ok, fail) => {
    server.stdout.once("data", ok);
    server.once("exit", (code) => fail(new Error(`viewer exited ${code}`)));
  });
});
after(async () => { server?.kill(); await db?.end(); });

test("only a local database is accepted", () => {
  for (const url of ["postgresql://u@/x?host=/tmp/s", "postgresql://u:p@localhost:5432/x", "postgresql://u:p@db:5432/x", "postgresql://u:p@127.0.0.1/x"]) assertLocal(url);
  for (const url of ["postgresql://u:p@aws.pooler.supabase.com:5432/x", "postgresql://u:p@localhost/x?host=evil.example", "postgresql://u@/x", "", undefined])
    assert.throws(() => assertLocal(url), url);
});

test("a request for another host name is refused", async () => {
  const status = await new Promise((ok) => request({ port: PORT, host: "127.0.0.1", headers: { host: "evil.example" } }, (r) => ok(r.statusCode)).end());
  assert.equal(status, 403);
});

test("the pages are light only, whatever the computer is set to", async () => {
  const { body } = await get();
  assert.match(body, /color-scheme:light[;}]/);
  assert.doesNotMatch(body, /light-dark\(|prefers-color-scheme/);
});

test("the table list shows exact counts and student schemas first", async () => {
  const { body } = await get({ page: "database" });
  const schemas = [...body.matchAll(/<summary>(\w+)/g)].map((m) => m[1]);
  assert.deepEqual(schemas.slice(0, 3), ["student", "assessment", "onboarding"]);
  const [{ n }] = await q("select count(*)::int n from student.course_record");
  assert.match(body, new RegExp(`>course_record <small>${n}</small>`));
});

test("sort, paging, literal search and bad input", async () => {
  const base = { s: "student", t: "course_record" };
  const [{ n }] = await q("select count(*)::int n from student.course_record");
  assert.equal(bodyRows((await get(base)).body), Math.min(n, 50));
  assert.match((await get({ ...base, q: "%%%___" })).body, /\b0 rows/);
  const bad = 'code"; drop table student.student; --';
  for (const extra of [{ o: bad }, { p: "1.5" }, { p: "-3" }, { f: "{broken" }, { f: JSON.stringify({ [bad]: "x" }) }, { row: "null" }, { row: JSON.stringify({ nope: "1" }) }, { n: "999999" }])
    assert.equal((await get({ ...base, ...extra })).status, 200, JSON.stringify(extra));
  assert.match((await get({ s: "student", t: bad })).body, /Students/);
});

test("rows open by primary key, by position in the table without one, and in views", async () => {
  const keyless = (await q(`select n.nspname s, c.relname t from pg_class c join pg_namespace n on n.oid=c.relnamespace
    where c.relkind='r' and n.nspname in ('student','assessment','kb') and c.reltuples>0
    and not exists (select 1 from pg_index i where i.indrelid=c.oid and i.indisprimary) order by 1,2 limit 1`))[0];
  const targets = [{ s: "student", t: "course_record" }, { s: "student", t: "v_profile" }, ...(keyless ? [keyless] : [])];
  for (const target of targets) {
    const link = hrefs((await get(target)).body.match(/<tr data-row[^>]*>/)?.[0])[0];
    assert.ok(link, `no row link for ${target.t}`);
    const row = await get(Object.fromEntries(link));
    assert.match(row.body, /<dl>/, target.t);
  }
});

test("history lists versions, or says why there are none", async () => {
  const [old] = await q("select attempt_id::text id, count(*)::int n from assessment.attempt_history h where exists (select 1 from assessment.attempt a where a.attempt_id=h.attempt_id) group by 1 order by 2 desc, 1 limit 1");
  if (old) {
    const html = section((await get({ s: "assessment", t: "attempt", row: JSON.stringify({ attempt_id: old.id }) })).body, "history");
    assert.equal([...html.matchAll(/<li data-version/g)].length, old.n);
  }
  const [fresh] = await q("select student_id from student.student s where not exists (select 1 from student.student_history h where h.student_id=s.student_id) limit 1");
  if (fresh) assert.match(section((await get({ s: "student", t: "student", row: JSON.stringify(fresh) })).body, "history"), /No earlier versions/);
  const view = hrefs((await get({ s: "student", t: "v_profile" })).body.match(/<tr data-row[^>]*>/)[0])[0];
  assert.match(section((await get(Object.fromEntries(view))).body, "history"), /No history for this table/);
});

test("linked records go both ways, including links declared in code", async () => {
  const [rec] = await q("select r.student_id, r.status, r.code, r.term from student.course_record r join kb.course c using (code) limit 1");
  const links = section((await get({ s: "student", t: "course_record", row: JSON.stringify(rec) })).body, "links");
  const targets = hrefs(links).map((p) => p.get("t"));
  assert.ok(targets.includes("course"), "declared link course_record.code -> course");
  assert.ok(targets.includes("student"), "foreign key course_record.student_id -> student");
  const back = section((await get({ s: "kb", t: "course", row: JSON.stringify({ code: rec.code }) })).body, "links");
  const incoming = hrefs(back).find((p) => p.get("t") === "course_record");
  const [{ n }] = await q("select count(*)::int n from student.course_record where code=$1", [rec.code]);
  assert.equal(bodyRows((await get(Object.fromEntries(incoming))).body), Math.min(n, 50));
  const [lost] = await q("select code from student.course_record r where not exists (select 1 from kb.course c where c.code=r.code) limit 1");
  if (lost) assert.match((await get({ s: "student", t: "course_record", f: JSON.stringify(lost) })).body, /rows/);
});

test("every link declared in code is offered, and a missing target says so", async () => {
  const pairs = [["student.course_record.code", "kb.course.code"], ["kb.course_skill_mapping.course_code", "kb.course.code"],
    ["kb.course_skill_mapping.skill_id", "kb.course_skill.id"], ["student.v_mastery.skill_id", "kb.skill.id"],
    ["assessment.attempt.item_id", "assessment.item.item_id"], ["assessment.attempt.student_id", "student.student.student_id"]];
  const linksFor = async (s, t, column, value) => {
    const list = await get({ s, t, f: JSON.stringify({ [column]: value }) });
    return section((await get(Object.fromEntries(hrefs(list.body.match(/<tr data-row[^>]*>/)[0])[0]))).body, "links");
  };
  for (const [from, to] of pairs) {
    const [s, t, column] = from.split("."), [ts, tt, target] = to.split(".");
    const exists = `exists (select 1 from ${ts}.${tt} b where b.${target}::text = a.${column}::text)`;
    const [hit] = await q(`select ${column}::text v from ${s}.${t} a where ${exists} limit 1`);
    if (hit) assert.ok(hrefs(await linksFor(s, t, column, hit.v)).some((p) => p.get("s") === ts && p.get("t") === tt), `${from} -> ${to}`);
    const [miss] = await q(`select ${column}::text v from ${s}.${t} a where ${column} is not null and not ${exists} limit 1`);
    if (miss) assert.match(await linksFor(s, t, column, miss.v), /not found/, `${from} unmatched`);
  }
});

test("a student page gathers current profile, courses, scores and mastery", async () => {
  const [{ student_id: id }] = await q("select student_id from student.course_record where invalid_at is null group by 1 order by count(*) desc, 1 limit 1");
  const { body } = await get({ student: id });
  for (const part of ["profile", "courses", "scores", "mastery", "linked"]) assert.ok(section(body, part) !== undefined, part);
  const count = async (sql) => (await q(sql, [id]))[0].n;
  assert.equal(bodyRows(section(body, "courses")), await count("select count(*)::int n from student.course_record where student_id=$1 and invalid_at is null"));
  assert.equal(bodyRows(section(body, "mastery")), await count("select count(*)::int n from student.v_mastery where student_id=$1"));
  assert.match(section(body, "courses"), /evidence_strength/);
  assert.match((await get({ student: "no-such-student" })).body, /No student/);
  assert.match((await get()).body, new RegExp(`\\?student=${encodeURIComponent(id)}`));
});

test("the student page names the goal and evidence skills instead of showing codes", async () => {
  const [goal] = await q(`select g.student_id, p.name from student.v_active_goal g join kb.goal_profile p on p.id=g.profile_ref and p.invalid_at is null
    join student.student s on s.student_id=g.student_id and s.invalid_at is null order by 1 limit 1`);
  if (goal) assert.ok(decode(section((await get({ student: goal.student_id })).body, "profile")).includes(goal.name));
  const [seen] = await q(`select d.student_id, k.name from student.engine_doc d cross join lateral jsonb_array_elements(d.doc->'evidence') e
    join kb.skill k on k.id=e->>'skill_id' and k.invalid_at is null where d.part='mastery' and d.invalid_at is null and e->>'invalid_at' is null order by 1,2 limit 1`);
  if (seen) assert.match(decode(section((await get({ student: seen.student_id })).body, "evidence")), new RegExp(`>${seen.name}<`));
});

test("view-only mode refuses every change", async () => {
  const port = PORT + 20;
  const viewOnly = spawn("node", [fileURLToPath(new URL("server.mjs", import.meta.url))], { env: { ...process.env, PORT: String(port), VIEWER_READ_ONLY: "1" }, stdio: ["ignore", "pipe", "inherit"] });
  try {
    await new Promise((ok, fail) => { viewOnly.stdout.once("data", ok); viewOnly.once("exit", (code) => fail(new Error(`viewer exited ${code}`))); });
    const here = `http://127.0.0.1:${port}`;
    for (const path of ["/edit", "/reset"]) {
      const response = await fetch(here + path, { method: "POST", headers: { origin: here, "content-type": "application/x-www-form-urlencoded" }, body: "kind=cpi" });
      assert.equal(response.status, 403, path);
      assert.match(await response.text(), /view only/);
    }
    assert.match(await (await fetch(here)).text(), /View only/);
  } finally {
    viewOnly.kill();
  }
});

test("the map shows every table and view once, with its links, and history tables only on request", async () => {
  const names = async (history) => (await q(`select n.nspname || '.' || c.relname name from pg_class c join pg_namespace n on n.oid=c.relnamespace
    where c.relkind in ('r','p','v','m') and n.nspname !~ '^pg_' and n.nspname <> 'information_schema' ${history ? "" : "and c.relname !~ '_history$'"}`)).map((r) => r.name).sort();
  const shown = (body) => [...body.matchAll(/data-table="([^"]+)"/g)].map((m) => m[1]).sort();
  const { body } = await get({ page: "map" });
  assert.deepEqual(shown(body), await names(false));
  assert.deepEqual(shown((await get({ page: "map", history: "1" })).body), await names(true));
  const edges = new Set([...body.matchAll(/data-from="([^"]+)" data-to="([^"]+)"/g)].map((m) => `${m[1]}>${m[2]}`));
  const keys = await q(`select a.nspname || '.' || ac.relname f, b.nspname || '.' || bc.relname t from pg_constraint c
    join pg_class ac on ac.oid=c.conrelid join pg_namespace a on a.oid=ac.relnamespace
    join pg_class bc on bc.oid=c.confrelid join pg_namespace b on b.oid=bc.relnamespace
    where c.contype='f' and c.conrelid <> c.confrelid and ac.relname !~ '_history$' and bc.relname !~ '_history$'`);
  assert.ok(keys.length > 10);
  for (const { f, t } of keys) assert.ok(edges.has(`${f}>${t}`), `${f} -> ${t}`);
  assert.match(body, /class="edge declared" data-from="student\.course_record" data-to="kb\.course"/);
  assert.doesNotMatch(body, /(src|href)="https?:/);
  assert.match((await get()).body, /\?page=map/);
});

test("the map draws links that exist only in the data, such as course codes, and guesses none", async () => {
  const body = (await get({ page: "map" })).body;
  const edges = [...body.matchAll(/data-from="([^"]+)" data-to="([^"]+)"/g)].map((m) => `${m[1]}>${m[2]}`);
  const holders = await q(`select c.table_schema s, c.table_name t from information_schema.columns c join information_schema.tables x using (table_schema, table_name)
    where c.column_name = 'course_code' and x.table_type = 'BASE TABLE' and c.table_name !~ '_history$' order by 1, 2`);
  let matching = 0;
  for (const { s, t } of holders) {
    const [{ filled, missing }] = await q(`select count(*)::int filled, count(*) filter (where not exists (select 1 from kb.course k where k.code = x.course_code))::int missing
      from (select distinct course_code from "${s}"."${t}" where course_code is not null) x`);
    if (filled && !missing) { matching++; assert.ok(edges.includes(`${s}.${t}>kb.course`), `${s}.${t} -> kb.course`); }
    const [{ keyed }] = await q(`select count(*)::int keyed from pg_constraint where contype='f' and conrelid = $1::regclass and confrelid = 'kb.course'::regclass`, [`${s}.${t}`]);
    const declared = ["kb.course_skill_mapping", "student.course_record"].includes(`${s}.${t}`);
    if (!filled && !keyed && !declared) assert.ok(!edges.includes(`${s}.${t}>kb.course`), `${s}.${t} is empty, nothing to go on`);
  }
  assert.ok(matching >= 2, "expected tables whose course codes match");
  assert.equal(new Set(edges).size, edges.length, "each pair of tables is drawn once");
});

test("a course no longer in the catalogue still shows its title, marked as such", async () => {
  const [rec] = await q(`select r.student_id, c.title from student.course_record r join kb.course c on c.code=r.code
    where r.invalid_at is null and c.invalid_at is not null and c.title is not null order by 1,2 limit 1`);
  if (!rec) return;
  const courses = decode(section((await get({ student: rec.student_id })).body, "courses"));
  assert.ok(courses.includes(rec.title));
  assert.match(courses, />not in current catalogue since \d{4}-\d{2}-\d{2}</);
});

test("coverage numbers equal direct queries and name their source", async () => {
  const { body } = await get({ page: "coverage" });
  const shown = Object.fromEntries([...body.matchAll(/data-measure="([^"]+)">(\d+)</g)].map((m) => [decode(m[1]), Number(m[2])]));
  const one = async (sql, args) => (await q(sql, args))[0].n;
  for (const { programme_id: p } of await q("select distinct programme_id from student.student where invalid_at is null")) {
    const dept = p.split("_").slice(1).join("_");
    assert.equal(shown[`courses:${p}`], await one("select count(*)::int n from kb.course where dept=$1 and invalid_at is null", [dept]), p);
    assert.equal(shown[`topics:${p}`], await one("select count(*)::int n from kb.topic t join kb.course c on c.code=t.course_code where c.dept=$1 and c.invalid_at is null and t.invalid_at is null", [dept]), p);
  }
  assert.equal(shown.skills, await one("select count(*)::int n from kb.skill where invalid_at is null"));
  assert.equal(shown.items, await one("select count(*)::int n from assessment.item where invalid_at is null"));
  assert.equal(shown.source_questions, await one("select count(*)::int n from kb.source_question where invalid_at is null"));
  assert.equal(shown.students, await one("select count(*)::int n from student.student where invalid_at is null"));
  assert.match(body, /kb\.course where dept/);
});

test("the schema is unchanged after all of the above", async () => {
  assert.equal(await fingerprint(), schemaBefore);
});
