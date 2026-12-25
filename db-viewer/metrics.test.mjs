// The Metrics page. Reads the local database only; nothing is changed.
// Run: CALENDAR_STUDENTS_DIR= node --env-file=<.env with DATABASE_URL> --test metrics.test.mjs
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { after, before, test } from "node:test";
import { compute, MASTERY_THRESHOLD, pct, semesterOf } from "./pages/metrics.mjs";

const PORT = 4197;
let server;
const get = async (params = {}) => (await fetch(`http://127.0.0.1:${PORT}/?${new URLSearchParams(params)}`)).text();
const d = (s) => new Date(`${s}T12:00:00`);
const NOW = d("2026-12-02");

before(async () => {
  server = spawn("node", [fileURLToPath(new URL("server.mjs", import.meta.url))], { env: { ...process.env, PORT: String(PORT), CALENDAR_STUDENTS_DIR: "" }, stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((ok, fail) => { server.stdout.once("data", ok); server.once("exit", (c) => fail(new Error(`viewer exited ${c}`))); });
});
after(() => server?.kill());

test("percentages are N/A when nothing was eligible", () => {
  assert.equal(pct(0, 0), "N/A");
  assert.equal(pct(1, 4), "25%");
});

test("a semester runs Jul–Dec or Jan–Jun", () => {
  assert.equal(semesterOf(NOW).from.getMonth(), 6);
  assert.equal(semesterOf(d("2026-03-10")).from.getMonth(), 0);
});

test("tasks count only from the student's first plan", () => {
  const facts = {
    students: [{ id: "a", goalAt: d("2026-11-20"), planAt: d("2026-11-21"), deferred: 0 }, { id: "b", goalAt: null, planAt: null, deferred: 0 }],
    onboarding: [{ studentId: "a", status: "committed", createdAt: d("2026-11-20") }, { studentId: "b", status: "active", createdAt: d("2026-11-25") }],
    tasks: [
      { studentId: "a", at: d("2026-11-10"), kind: "x" }, // before the plan: left out
      { studentId: "a", at: d("2026-11-22"), kind: "x" },
      { studentId: "a", at: d("2026-11-28"), kind: "x" },
      { studentId: "b", at: d("2026-11-28"), kind: "x" }, // no plan: left out
    ],
    work: [], turns: [{ studentId: "a", at: d("2026-11-30") }],
  };
  const m = compute(facts, "28", NOW);
  assert.deepEqual(m.engagement, { tasks: 2, students: 1 });
  assert.deepEqual(m.onboarding, { started: 2, done: 1 });
  assert.deepEqual(m.activation, { done: 1, of: 1 });
  assert.deepEqual(m.plans, { intake: 1, planned: 1, deferred: 0 });
  assert.equal(m.usage.questions, 1);
  assert.equal(m.retention[1].of, 1); // day 0 was 22 Nov, day 1 reached
  assert.equal(m.retention[1].back, 0);
});

test("an empty database gives zeros, not errors", () => {
  const m = compute({ students: [], onboarding: [], tasks: [], work: [], turns: [] }, "all", NOW);
  assert.equal(m.engagement.tasks, 0);
  assert.equal(pct(m.activation.done, m.activation.of), "N/A");
});

test("the page renders with window pills and honest gaps", async () => {
  const body = await get({ page: "metrics" });
  assert.match(body, /aria-current="page"[^>]*>Metrics</);
  for (const w of ["Last 7 days", "Last 28 days", "This semester", "All time"]) assert.match(body, new RegExp(w));
  assert.match(body, /data-metric="nps"[\s\S]*?No data yet/);
  assert.match(await get({ page: "metrics", window: "all" }), /data-metric="engagement"/);
});

const E = (studentId, kind, at, more = {}) => ({ studentId, kind, at: d(at), ...more });
const base = { students: [], onboarding: [], tasks: [], work: [], turns: [] };

test("exposure, open rate, rating, NPS and explain-and-correct use one answer per student", () => {
  const events = [
    E("a", "exposure", "2026-11-30"), E("a", "exposure", "2026-12-01"), E("b", "exposure", "2026-11-30"),
    E("a", "app_open", "2026-11-30"), E("b", "app_open", "2026-11-29"), // b opened before being exposed: not counted
    E("a", "rating", "2026-12-01", { value: 5, ref: "q1" }), E("a", "rating", "2026-12-01", { value: 1, ref: "q1" }), E("b", "rating", "2026-12-01", { value: 3, ref: "q1" }),
    E("a", "nps", "2026-12-01", { value: 10 }), E("b", "nps", "2026-12-01", { value: 6 }), E("c", "nps", "2026-12-01", { value: 8 }),
    E("a", "explain_correct", "2026-12-01", { understood: true, corrected: true }), E("b", "explain_correct", "2026-12-01", { understood: true, corrected: false }),
  ];
  const m = compute({ ...base, events }, "28", NOW);
  assert.deepEqual(m.exposure, { students: 2, opened: 1 });
  assert.deepEqual(m.usefulness, { rated: 2, high: 1 }); // a's first rating (5) and b's (3)
  assert.deepEqual(m.nps, { n: 3, promoters: 1, detractors: 1 });
  assert.deepEqual(m.explain, { attempts: 2, both: 1, explanation: 1, correction: 0, neither: 0 });
});

test("mastery gain counts a skill once, when it goes from below the threshold to meeting it", () => {
  const T = MASTERY_THRESHOLD;
  const events = [
    E("a", "mastery", "2026-11-20", { skill: "s1", before: 40, after: 55 }), E("a", "mastery", "2026-11-25", { skill: "s1", before: 55, after: T + 5 }), // baseline 40, follow-up T+5
    E("a", "mastery", "2026-11-26", { skill: "s2", before: 30, after: 45 }), // below, never reached
    E("b", "mastery", "2026-11-26", { skill: "s1", before: T + 10, after: T + 15 }), // started above: not a qualifying pair
  ];
  const work = [{ studentId: "a", at: d("2026-11-22"), minutes: 120 }];
  const students = [{ id: "a", planAt: d("2026-11-01") }];
  const m = compute({ ...base, students, work, events }, "28", NOW);
  assert.deepEqual({ below: m.mastery.below, verified: m.mastery.verified, gain: m.mastery.gain, hours: m.mastery.hours }, { below: 2, verified: 1, gain: T + 5 - 40, hours: 2 });
});

test("the goal-aligned plan counts E, A, G, P and V", () => {
  const mk = (id, extra) => ({ id, goalAt: d("2026-11-20"), planAt: null, deferred: 0, profileRef: "g1", assessed: true, acceptedGoals: ["g1"], planRefs: [], ...extra });
  const students = [
    mk("not-assessed", { assessed: false }), mk("mismatch", { acceptedGoals: ["g9"] }), mk("no-plan"),
    mk("wrong-goal-plan", { planAt: d("2026-11-21"), planRefs: ["g9"] }), mk("passes", { planAt: d("2026-11-21"), planRefs: ["g1"] }),
  ];
  assert.deepEqual(compute({ ...base, students }, "28", NOW).goalPlan, { E: 5, A: 4, G: 3, P: 2, V: 1 });
});

test("the events table exists and has no rows that break its rules", async () => {
  const { read } = await import("./db.mjs");
  const [{ n }] = await read("select count(*)::int n from student.metric_event");
  assert.ok(n >= 0);
  const [{ bad }] = await read("select count(*)::int bad from student.metric_event where kind in ('rating','nps') and value is null");
  assert.equal(bad, 0);
});
