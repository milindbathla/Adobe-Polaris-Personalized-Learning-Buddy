// Product success metrics from the team's "Tentative Product Success & eval metrics" sheet, counted from what is
// stored now plus the events the web app records. Read only: it changes nothing in the database. A measure with nothing recorded says so.
import fs from "node:fs";
import path from "node:path";
import { read } from "../db.mjs";
import { badge, esc, href } from "../html.mjs";
import { pills } from "../ui.mjs";

const DAY = 86_400_000;
/** The mastery level a skill must reach to count as verified (the sheet leaves the value to be locked before the pilot). */
export const MASTERY_THRESHOLD = 70;
const day = (d) => d.toLocaleDateString("en-CA"); // 2026-12-02, in the viewer's own time zone
const at = (value) => (value ? new Date(value) : null);

/** The reporting windows. "This semester" is the half-year the date falls in (ODD terms run July to December). */
export const WINDOWS = [
  { key: "7", words: "Last 7 days" }, { key: "28", words: "Last 28 days" }, { key: "84", words: "Last 84 days" },
  { key: "sem", words: "This semester" }, { key: "all", words: "All time" },
];

export function semesterOf(now) {
  const odd = now.getMonth() >= 6;
  return { from: new Date(now.getFullYear(), odd ? 6 : 0, 1), to: new Date(now.getFullYear(), odd ? 12 : 6, 1) };
}

export function windowOf(key, now) {
  if (key === "all") return { from: null, to: now };
  if (key === "sem") return { from: semesterOf(now).from, to: now };
  return { from: new Date(now.getTime() - Number(key) * DAY), to: now };
}

const inside = (when, w) => when <= w.to && (!w.from || when >= w.from);

/** "n of d" as a percentage, or N/A when nothing was eligible (the sheet's reporting rule). */
export const pct = (n, d) => (d ? `${Math.round((100 * n) / d)}%` : "N/A");
const ratio = (n, d) => (d ? (n / d).toFixed(1) : "N/A");

/**
 * Every number on the page, from plain facts (so it can be tested without a database):
 *   students      [{ id, goalAt, planAt, deferred }]   first goal intake, first plan, whole-degree rules it deferred
 *   onboarding    [{ studentId, status, createdAt }]    one row per onboarding started
 *   tasks         [{ studentId, at, kind }]             recommended tasks completed
 *   work          [{ studentId, at, minutes }]          active work on recommended tasks
 *   turns         [{ studentId, at }]                   questions asked to Polaris
 * A task counts only from the moment the student has a plan, because a recommendation cannot be acted on before there
 * is one. That also leaves out history that was loaded into the database rather than done in the app.
 */
export function compute(facts, key, now) {
  const w = windowOf(key, now);
  const sem = semesterOf(now);
  const plan = new Map(facts.students.filter((s) => s.planAt).map((s) => [s.id, s.planAt]));
  const tasks = facts.tasks.filter((t) => plan.has(t.studentId) && t.at >= plan.get(t.studentId) && t.at <= now);
  const among = (list, range) => list.filter((x) => inside(x.at, range));
  const uniq = (list) => new Set(list.map((x) => x.studentId));

  const inWindow = among(tasks, w);
  const activeWindow = uniq(inWindow);

  // Funnel
  const started = facts.onboarding.filter((o) => inside(o.createdAt, w));
  const done = started.filter((o) => o.status === "committed");
  const onboarded = new Set(done.map((o) => o.studentId).filter(Boolean));
  const activated = [...onboarded].filter((id) => tasks.some((t) => t.studentId === id));

  // Stickiness: this week's active students against everyone active this semester
  const week = uniq(among(tasks, { from: new Date(now.getTime() - 7 * DAY), to: now }));
  const semester = uniq(among(tasks, { from: sem.from, to: now }));

  // Retention, from each student's first counted task (day 0). A checkpoint counts once its day has been reached.
  const first = new Map();
  for (const t of [...tasks].sort((a, b) => a.at - b.at)) if (!first.has(t.studentId)) first.set(t.studentId, day(t.at));
  const days = new Map();
  for (const t of tasks) (days.get(t.studentId) ?? days.set(t.studentId, new Set()).get(t.studentId)).add(day(t.at));
  const today = day(now);
  const retention = Object.fromEntries([1, 7, 28].map((n) => {
    const reached = [...first].filter(([, d0]) => day(new Date(new Date(`${d0}T12:00:00`).getTime() + n * DAY)) <= today);
    const back = reached.filter(([id, d0]) => days.get(id).has(day(new Date(new Date(`${d0}T12:00:00`).getTime() + n * DAY))));
    return [n, { back: back.length, of: reached.length }];
  }));
  const month = (offset) => {
    const from = new Date(now.getFullYear(), now.getMonth() + offset, 1);
    return uniq(among(tasks, { from, to: new Date(now.getFullYear(), now.getMonth() + offset + 1, 1) }));
  };
  const before = month(-2), last = month(-1);
  const mom = { back: [...before].filter((id) => last.has(id)).length, of: before.size };

  // Plans
  const intake = facts.students.filter((s) => s.goalAt && inside(s.goalAt, w));
  const planned = intake.filter((s) => s.planAt);
  const deferred = planned.filter((s) => s.deferred > 0);

  // Hours of active work, this semester
  const hours = new Map();
  for (const x of among(facts.work.filter((x) => plan.has(x.studentId) && x.at >= plan.get(x.studentId)), { from: sem.from, to: now }))
    hours.set(x.studentId, (hours.get(x.studentId) ?? 0) + x.minutes / 60);
  const byKind = {};
  for (const t of inWindow) byKind[t.kind] = (byKind[t.kind] ?? 0) + 1;
  const turns = among(facts.turns, w);

  // Goal-aligned, valid plan (the sheet's E, A, G, P, V), for students whose first goal was set in the period
  const E = intake;
  const A = E.filter((s) => s.assessed);
  const G = A.filter((s) => s.profileRef && s.acceptedGoals?.includes(s.profileRef));
  const P = G.filter((s) => s.planAt);
  const V = P.filter((s) => s.planRefs?.includes(s.profileRef));

  // Events the web app records (exposure, Polaris opened, rating, NPS, mastery, explain-and-correct)
  const events = (facts.events ?? []).filter((e) => inside(e.at, w));
  const firstOf = (list, keyOf) => { const seen = new Map(); for (const e of [...list].sort((a, b) => a.at - b.at)) if (!seen.has(keyOf(e))) seen.set(keyOf(e), e); return [...seen.values()]; };
  const ofKind = (k) => events.filter((e) => e.kind === k);
  const exposed = firstOf(ofKind("exposure"), (e) => e.studentId);
  const openAfter = exposed.filter((x) => ofKind("app_open").some((o) => o.studentId === x.studentId && o.at >= x.at));
  const ratings = firstOf(ofKind("rating"), (e) => `${e.studentId}|${e.ref ?? ""}`);
  const nps = firstOf(ofKind("nps"), (e) => e.studentId);
  const promoters = nps.filter((e) => e.value >= 9).length, detractors = nps.filter((e) => e.value <= 6).length;
  const attempts = firstOf(ofKind("explain_correct"), (e) => e.studentId);
  const outcome = { both: 0, explanation: 0, correction: 0, neither: 0 };
  for (const e of attempts) outcome[e.understood && e.corrected ? "both" : e.understood ? "explanation" : e.corrected ? "correction" : "neither"]++;
  // Mastery: per student and skill, the first baseline and the latest follow-up in the period; a pair counts once, when it
  // moves from below the mastery threshold to meeting it.
  const pairs = new Map();
  for (const e of [...ofKind("mastery")].sort((a, b) => a.at - b.at)) {
    const k = `${e.studentId}|${e.skill}`;
    pairs.set(k, { before: pairs.get(k)?.before ?? e.before, after: e.after });
  }
  const below = [...pairs.values()].filter((p) => p.before < MASTERY_THRESHOLD);
  const verified = below.filter((p) => p.after >= MASTERY_THRESHOLD);
  const gain = verified.reduce((a, p) => a + (p.after - p.before), 0);
  const windowHours = facts.work.filter((x) => plan.has(x.studentId) && x.at >= plan.get(x.studentId) && inside(x.at, w)).reduce((a, x) => a + x.minutes / 60, 0);

  return {
    window: w, students: facts.students.length, withPlan: plan.size,
    onboarding: { started: started.length, done: done.length },
    activation: { done: activated.length, of: onboarded.size },
    engagement: { tasks: inWindow.length, students: activeWindow.size },
    stickiness: { week: week.size, semester: semester.size },
    retention, mom,
    plans: { intake: intake.length, planned: planned.length, deferred: deferred.length },
    focus: { tasks: inWindow.length, week: week.size, byKind, over18: [...hours.values()].filter((h) => h >= 18).length, hours: [...hours.values()].reduce((a, b) => a + b, 0) },
    usage: { questions: turns.length, students: uniq(turns).size },
    goalPlan: { E: E.length, A: A.length, G: G.length, P: P.length, V: V.length },
    exposure: { students: exposed.length, opened: openAfter.length },
    usefulness: { rated: ratings.length, high: ratings.filter((e) => e.value >= 4).length },
    nps: { n: nps.length, promoters, detractors },
    explain: { attempts: attempts.length, ...outcome },
    mastery: { pairs: pairs.size, below: below.length, verified: verified.length, gain, hours: windowHours },
  };
}

// ---------------------------------------------------------------- reading the facts

/** What the web app records itself (exposure, Polaris opened, rating, NPS, mastery, explain-and-correct): student.metric_event. */
async function webEvents() {
  return (await rows(`select student_id, kind, at, value, skill, before_score, after_score, understood, corrected from student.metric_event order by at`))
    .map((r) => ({ studentId: r.student_id, kind: r.kind, at: at(r.at), value: r.value === null ? undefined : Number(r.value), skill: r.skill ?? undefined,
      before: r.before_score === null ? undefined : Number(r.before_score), after: r.after_score === null ? undefined : Number(r.after_score),
      understood: r.understood ?? undefined, corrected: r.corrected ?? undefined }));
}

const rows = (sql) => read(sql).catch(() => []);

/** Study blocks the planner made and the student marked done. The calendar is kept in files, not in the database. */
function calendarTasks() {
  const dir = process.env.CALENDAR_STUDENTS_DIR;
  if (!dir || !fs.existsSync(dir)) return { tasks: [], available: false };
  const tasks = [];
  for (const id of fs.readdirSync(dir)) {
    const file = path.join(dir, id, "calendar.json");
    if (!fs.existsSync(file)) continue;
    try {
      for (const e of JSON.parse(fs.readFileSync(file, "utf8")).active_events ?? [])
        if (e.type === "STUDY_BLOCK" && e.status === "DONE" && e.created_by === "PLANNER") tasks.push({ studentId: id, at: at(e.end ?? e.start), kind: "study block" });
    } catch {
      // an unreadable calendar file is left out rather than failing the page
    }
  }
  return { tasks, available: true };
}

export async function loadFacts() {
  const docs = await rows(`select student_id, part, doc from student.engine_doc where invalid_at is null and part in ('plans','goals')`);
  const ids = (await rows(`select student_id from student.student where invalid_at is null order by 1`)).map((r) => r.student_id);
  const goal = new Map(), plan = new Map();
  for (const d of docs) {
    if (d.part === "goals") {
      const goals = (d.doc.active_goals ?? []).filter((g) => g.valid_from);
      const earliest = goals.sort((a, b) => at(a.valid_from) - at(b.valid_from))[0];
      if (earliest) goal.set(d.student_id, { at: at(earliest.valid_from), ref: earliest.profile_ref ?? null });
    } else {
      const first = [...(d.doc.plans ?? [])].filter((p) => p.created_at).sort((a, b) => at(a.created_at) - at(b.created_at))[0];
      if (first) plan.set(d.student_id, { at: at(first.created_at), deferred: (first.deferred_rules ?? []).length, refs: first.active_goal_refs ?? [] });
    }
  }
  // What onboarding assessed: the goal the student accepted (and their other picks), and whether the assessment report exists.
  const sessions = await rows(`select s.student_id, s.status, s.created_at, s.state->'goal'->'accepted'->>'goal_id' accepted,
      (select jsonb_agg(x->>'goal_id') from jsonb_array_elements(coalesce(s.state->'goal'->'secondaries', '[]'::jsonb)) x) others,
      exists (select 1 from onboarding.report r where r.session_id = s.session_id) has_report
    from onboarding.session s where s.invalid_at is null`);
  const assessed = new Map();
  for (const r of sessions) if (r.status === "committed" && r.has_report && !assessed.has(r.student_id)) assessed.set(r.student_id, [r.accepted, ...(r.others ?? [])].filter(Boolean));
  const students = ids.map((id) => ({
    id, goalAt: goal.get(id)?.at ?? null, profileRef: goal.get(id)?.ref ?? null, planAt: plan.get(id)?.at ?? null,
    deferred: plan.get(id)?.deferred ?? 0, planRefs: plan.get(id)?.refs ?? [], assessed: assessed.has(id), acceptedGoals: assessed.get(id) ?? [],
  }));
  const onboarding = sessions.map((r) => ({ studentId: r.student_id, status: r.status, createdAt: at(r.created_at) }));
  const cal = calendarTasks();
  const tasks = [
    ...cal.tasks,
    ...(await rows(`select student_id, finished_at t from assessment.session where invalid_at is null and status='finished' and finished_at is not null`)).map((r) => ({ studentId: r.student_id, at: at(r.t), kind: "quiz" })),
    ...(await rows(`select student_id, max(answered_at) t from student.practice_attempt where invalid_at is null group by student_id, set_id having count(*) = count(answered_at)`)).map((r) => ({ studentId: r.student_id, at: at(r.t), kind: "practice set" })),
    ...(await rows(`select student_id, finished_at t from teachback.session where invalid_at is null and status in ('completed','finished','done') and finished_at is not null`)).map((r) => ({ studentId: r.student_id, at: at(r.t), kind: "teach-back" })),
    ...(await rows(`select student_id, completed_at t from student.assignment where invalid_at is null and created_by='agent' and status in ('completed','graded') and completed_at is not null`)).map((r) => ({ studentId: r.student_id, at: at(r.t), kind: "Polaris's project" })),
  ];
  const work = [
    ...(await rows(`select student_id, started_at t, minutes from student.study_session where invalid_at is null`)).map((r) => ({ studentId: r.student_id, at: at(r.t), minutes: Number(r.minutes) })),
    ...(await rows(`select student_id, answered_at t, coalesce(seconds,0)/60.0 m from student.practice_attempt where invalid_at is null and answered_at is not null`)).map((r) => ({ studentId: r.student_id, at: at(r.t), minutes: Number(r.m) })),
  ];
  const turns = (await rows(`select student_id, at from orchestrator.turn where role='student'`)).map((r) => ({ studentId: r.student_id, at: at(r.at) }));
  return { students, onboarding, tasks, work, turns, events: await webEvents(), calendarAvailable: cal.available };
}

// ---------------------------------------------------------------- the page

const CSS = `<style>
.mx{--c-good:#0b8f7b;--c-info:#3b63fb;--c-warn:#e0891a;--c-bad:#d6342f;--c-idle:#c9ccd3}
.mx .row{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:14px;margin:12px 0}
.mx .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:14px 0 6px}
.mx .kpi{position:relative;background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 16px 14px 20px;overflow:hidden}
.mx .kpi::before{content:"";position:absolute;left:0;top:0;bottom:0;width:6px;background:var(--c-idle)}
.mx .kpi.bad::before{background:var(--c-bad)}.mx .kpi.bad b::after{content:" \\25BC";font-size:16px;color:var(--c-bad)}
.mx .kpi span{display:block;font-size:13px;color:var(--muted)}.mx .kpi b{display:block;font-size:34px;line-height:1.15;color:var(--ink);font-variant-numeric:tabular-nums}
.mx .kpi.none b{font-size:22px;color:var(--muted)}.mx .kpi small{display:block;min-height:1.3em}
.mx .panel{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px 18px}
.mx .panel h3{margin:0 0 2px;font-size:16px}.mx .panel .sub{margin:0 0 12px;font-size:13px}
.mx .hbar{display:grid;grid-template-columns:minmax(110px,150px) 1fr auto;gap:10px;align-items:center;margin:8px 0;font-size:14px}
.mx .track{height:14px;border-radius:99px;background:var(--hover);overflow:hidden}.mx .track i{display:block;height:100%;border-radius:99px;background:var(--c-info);min-width:0}
.mx .hbar b{font-variant-numeric:tabular-nums;color:var(--ink);min-width:3.5ch;text-align:right}.mx .hbar small{margin-left:6px}
.mx .cols{display:flex;align-items:flex-end;gap:14px;height:150px;padding-top:8px}
.mx .col{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;gap:4px}
.mx .col i{display:block;width:100%;max-width:64px;border-radius:10px 10px 4px 4px;background:var(--c-info);min-height:3px}
.mx .col b{font-size:15px;color:var(--ink)}.mx .col span{font-size:12px;color:var(--muted);text-align:center}
.mx .col.idle i{background:var(--c-idle);opacity:.5}
.mx .stack{display:flex;height:22px;border-radius:99px;overflow:hidden;background:var(--hover);margin:8px 0 6px}.mx .stack i{display:block;height:100%}
.mx .legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:13px;color:var(--sub)}.mx .legend span::before{content:"";display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;background:var(--k)}
.mx .none-card{border-style:dashed;background:transparent}.mx .track i[style*="c-good"]{background-image:repeating-linear-gradient(45deg,rgba(255,255,255,.5) 0 4px,transparent 4px 8px)}.mx .none-card .big{font-size:18px;color:var(--muted);font-weight:700}
.mx .mini{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px;margin-top:12px}.mx .mini div{background:var(--fill);border-radius:12px;padding:8px 12px}.mx .mini b{display:block;font-size:20px;color:var(--ink)}.mx .mini span{font-size:12px;color:var(--muted)}
.mx h3.sec{margin:26px 0 0;font-size:19px;color:var(--ink)}
</style>`;

const of = (n, d, what) => (d ? `${n} of ${d} ${what}` : `no ${what} to count`);
const tone = (n, d, hi = 70, lo = 40) => (d ? ((p) => (p >= hi ? "good" : p >= lo ? "warn" : "bad"))((100 * n) / d) : "none");
const kpi = (key, label, value, note, t) => `<div class="kpi ${t}"><span>${esc(label)}</span><b data-metric="${esc(key)}">${esc(value)}</b><small>${esc(note)}</small></div>`;
const share = (n, d) => (d ? Math.max(2, Math.round((100 * n) / d)) : 0);
const hbar = (label, n, d, color = "var(--c-info)", extra = "") => `<div class="hbar"><span>${esc(label)}</span><div class="track" title="${n} of ${d}"><i style="width:${share(n, d)}%;background:${color}"></i></div><b>${n}${extra}</b></div>`;
const panel = (title, sub, body) => `<div class="panel"><h3>${esc(title)}</h3>${sub ? `<p class="sub">${esc(sub)}</p>` : ""}${body}</div>`;
const empty = (title, need) => `<div class="panel none-card"><h3>${esc(title)}</h3><div class="big">No data yet</div><p class="sub">${esc(need)}</p></div>`;
const stacked = (parts) => {
  const total = parts.reduce((a, p) => a + p.n, 0);
  return `<div class="stack" role="img" aria-label="${esc(parts.map((p) => `${p.label} ${p.n}`).join(", "))}">${parts.filter((p) => p.n).map((p) => `<i style="width:${(100 * p.n) / total}%;background:${p.color}" title="${esc(p.label)} ${p.n}"></i>`).join("")}</div>
  <div class="legend">${parts.map((p) => `<span style="--k:${p.color}">${esc(p.label)} ${p.n}</span>`).join("")}</div>`;
};
const column = (label, n, d) => `<div class="col${d ? "" : " idle"}"><b>${pct(n, d)}</b><i style="height:${d ? Math.max(3, Math.round((100 * n) / d)) : 3}%" title="${n} of ${d}"></i><span>${esc(label)}${d ? `<br>${n}/${d}` : ""}</span></div>`;

export function render(m, key, calendarAvailable = true) {
  const words = WINDOWS.find((x) => x.key === key).words;
  const span = m.window.from ? `${day(m.window.from)} to ${day(m.window.to)}` : `up to ${day(m.window.to)}`;
  const r = m.retention, g = m.goalPlan, ms = m.mastery, ex = m.explain, u = m.usefulness, n = m.nps, f = m.focus;
  const GOOD = "var(--c-good)", INFO = "var(--c-info)", WARN = "var(--c-warn)", BAD = "var(--c-bad)", IDLE = "var(--c-idle)";
  const npsScore = n.n ? Math.round((100 * (n.promoters - n.detractors)) / n.n) : null;
  const kinds = Object.entries(f.byKind).sort((a, b) => b[1] - a[1]);
  const kindTotal = kinds.reduce((a, [, c]) => a + c, 0);
  return `${CSS}<div class="mx"><h2>Metrics</h2>
  <p class="sub" data-metric="period">${esc(words)} · ${esc(span)} · ${m.students} students, ${m.withPlan} with a plan (demo data, a pilot sample)</p>
  ${pills(WINDOWS.map((x) => ({ href: href({ page: "metrics", window: x.key }), text: x.words, on: x.key === key })), "Reporting window")}
  ${calendarAvailable ? "" : `<div class="banner warn" role="alert">Calendar folder not set (CALENDAR_STUDENTS_DIR): study blocks marked done are not counted.</div>`}

  <div class="kpis">
    ${kpi("activation", "Activation", pct(m.activation.done, m.activation.of), of(m.activation.done, m.activation.of, "onboarded"), tone(m.activation.done, m.activation.of))}
    ${kpi("retention_d7", "Day 7 retention", pct(r[7].back, r[7].of), of(r[7].back, r[7].of, "students"), tone(r[7].back, r[7].of, 40, 20))}
    ${kpi("goal_match", "Valid plan on goal", pct(g.V, g.E), of(g.V, g.E, "goal students"), tone(g.V, g.E))}
    ${kpi("nps", "Net Promoter Score", npsScore === null ? "—" : String(npsScore), npsScore === null ? "No data yet" : `${n.n} answers`, npsScore === null ? "none" : npsScore >= 30 ? "good" : npsScore >= 0 ? "warn" : "bad")}
    ${kpi("mastery_gain", "Mastery gain per hour", ms.below && ms.hours ? `${(ms.gain / ms.hours).toFixed(1)}` : "—", ms.below ? `${ms.verified} of ${ms.below} skills verified` : "No data yet", ms.below ? (ms.verified ? "good" : "warn") : "none")}
  </div>

  <h3 class="sec">Funnel and retention</h3>
  <div class="row">
    ${panel("Funnel", "Students at each step", [
      hbar("Saw Ask Polaris", m.exposure.students, m.exposure.students || 1, IDLE),
      hbar("Opened Polaris", m.exposure.opened, m.exposure.students, INFO, `<small>${pct(m.exposure.opened, m.exposure.students)}</small>`),
      hbar("Onboarding started", m.onboarding.started, m.onboarding.started || 1, IDLE),
      hbar("Onboarding done", m.onboarding.done, m.onboarding.started, INFO, `<small>${pct(m.onboarding.done, m.onboarding.started)}</small>`),
      hbar("First task done", m.activation.done, m.activation.of, GOOD, `<small>${pct(m.activation.done, m.activation.of)}</small>`),
    ].join(""))}
    ${panel("Retention", "Students back after their first task", `<div class="cols">${column("Day 1", r[1].back, r[1].of)}${column("Day 7", r[7].back, r[7].of)}${column("Day 28", r[28].back, r[28].of)}${column("Month on month", m.mom.back, m.mom.of)}</div>`)}
    ${panel("Stickiness", "Active this week vs this semester", hbar("Last 7 days", m.stickiness.week, m.stickiness.semester, INFO) + hbar("This semester", m.stickiness.semester, m.stickiness.semester || 1, IDLE) + `<div class="mini"><div><b data-metric="stickiness">${pct(m.stickiness.week, m.stickiness.semester)}</b><span>week ÷ semester</span></div></div>`)}
  </div>

  <h3 class="sec">Plans</h3>
  <div class="row">
    ${panel("Goal to valid plan", "Students whose first goal fell in the period", [
      hbar("Set a goal", g.E, g.E || 1, IDLE), hbar("Assessed", g.A, g.E, INFO), hbar("Goal confirmed", g.G, g.E, INFO), hbar("First plan", g.P, g.E, INFO), hbar("Plan on goal", g.V, g.E, GOOD),
    ].join("") + `<div class="mini"><div><b data-metric="first_plan_rate">${pct(m.plans.planned, m.plans.intake)}</b><span>got a first plan</span></div><div><b data-metric="first_plan_deferred">${m.plans.deferred}</b><span>plans with deferred rules</span></div></div>`)}
  </div>

  <h3 class="sec">Effectiveness</h3>
  <div class="row">
    ${n.n ? panel("Net Promoter Score", `${n.n} students, one answer each`, stacked([{ label: "Detractors", n: n.detractors, color: BAD }, { label: "Passives", n: n.n - n.promoters - n.detractors, color: IDLE }, { label: "Promoters", n: n.promoters, color: GOOD }])) : empty("Net Promoter Score", "Asked once, after a student's first quiz result")}
    ${u.rated ? panel("Recommendation usefulness", "Rated 4 or 5 out of 5", hbar("Rated 4 or 5", u.high, u.rated, GOOD, `<small>${pct(u.high, u.rated)}</small>`) + hbar("Rated lower", u.rated - u.high, u.rated, WARN)) : empty("Recommendation usefulness", "Asked after each quiz")}
    ${ex.attempts ? panel("Explain and correct", `${ex.attempts} students took the two-step test`, stacked([{ label: "Both", n: ex.both, color: GOOD }, { label: "Explained only", n: ex.explanation, color: INFO }, { label: "Corrected only", n: ex.correction, color: WARN }, { label: "Neither", n: ex.neither, color: BAD }])) : empty("Explain and correct", "Nobody has taken the test yet (Settings, Support)")}
    ${ms.below ? panel("Mastery", `Skills below ${MASTERY_THRESHOLD} at baseline`, hbar("Reached " + MASTERY_THRESHOLD, ms.verified, ms.below, GOOD) + `<div class="mini"><div><b>${ms.gain.toFixed(0)}</b><span>points gained</span></div><div><b>${ms.hours.toFixed(1)}</b><span>active hours</span></div></div>`) : empty("Mastery gain", "Needs skills measured below the mastery level")}
  </div>

  <h3 class="sec">Focus</h3>
  <div class="row">
    ${panel("Recommendations acted on", `${kindTotal} in the period`, kinds.length ? kinds.map(([k, c], i) => hbar(k === "quiz" ? "Quizzes" : k[0].toUpperCase() + k.slice(1) + "s", c, kindTotal, [INFO, GOOD, WARN, "#8b5cf6", "#0ea5b7"][i % 5])).join("") : `<p class="empty">None yet.</p>`)}
    ${panel("This week and this semester", "", `<div class="mini"><div><b data-metric="acted_on">${f.tasks}</b><span>tasks done</span></div><div><b data-metric="weekly_students">${f.week}</b><span>students active this week</span></div><div><b data-metric="hours_18">${f.over18}</b><span>students with 18+ hours</span></div><div><b data-metric="engagement">${ratio(m.engagement.tasks, m.engagement.students)}</b><span>tasks per active student</span></div><div><b>${f.hours.toFixed(1)}</b><span>active hours in total</span></div><div><b data-metric="buddy_questions">${m.usage.questions}</b><span>Polaris questions (${m.usage.students} students)</span></div></div>`)}
  </div>

  <details><summary>How each number is counted</summary>
  <table><thead><tr><th>What counts</th><th>Where it comes from</th></tr></thead><tbody>
  <tr><td>A recommended task done, once the student has a plan</td><td>Planner study blocks marked done (calendar files); finished quizzes; practice sets fully answered; finished teach-backs; completed Polaris projects</td></tr>
  <tr><td>Onboarding, first goal, first plan</td><td><code>onboarding.session</code>; <code>student.engine_doc</code> (goals, earliest plan)</td></tr>
  <tr><td>Active hours</td><td>Study timers and practice answer time</td></tr>
  <tr><td>Exposure, opened, ratings, NPS, mastery, explain-and-correct</td><td><code>student.metric_event</code>, recorded by the web app</td></tr>
  <tr><td>Polaris questions</td><td><code>orchestrator.turn</code>, student messages</td></tr>
  <tr><td>Retention</td><td>Day 0 is each student's first counted task; a checkpoint counts once its day has passed</td></tr>
  <tr><td>Plan on goal</td><td>Goal assessed, confirmed, and the first plan targets it. Deadlines are not checked.</td></tr>
  </tbody></table></details></div>`;
}

export async function metricsView(params, now = new Date()) {
  const key = WINDOWS.some((x) => x.key === params.get("window")) ? params.get("window") : "28";
  const facts = await loadFacts();
  return render(compute(facts, key, now), key, facts.calendarAvailable);
}
