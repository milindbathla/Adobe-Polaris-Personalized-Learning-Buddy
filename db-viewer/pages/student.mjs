// Everything about one student, current versions only (invalid_at is null).
import { ident, links, qualified, read } from "../db.mjs";
import { badge, cell, esc, friendly, grid, href } from "../html.mjs";
import { card, chip, drawer, hue, pills, ring } from "../ui.mjs";
import { editForm } from "./edit.mjs";

const SCORES_SHOWN = 100;
const table = (rows, columns, link, show) => grid(columns, rows, { link, show });
const section = (id, title, html) => `<section id="${id}"><h3>${title}</h3>${html}</section>`;

const CPI_BANDS = [["Below 7", 0, 7], ["7 to 8", 7, 8], ["8 to 9", 8, 9], ["9 and up", 9, Infinity]];

const columns = (title, items, tone) => {
  const top = Math.max(1, ...items.map(([, n]) => n));
  return `<div class="card chart"><span>${title}</span><div class="cols">${items.map(([name, n]) =>
    `<div><b>${n}</b><i class="${tone}" style="height:${Math.max(3, Math.round((40 * n) / top))}px"></i>${esc(name)}</div>`).join("")}</div></div>`;
};

// Counted from the rows listed, so it follows the search and the year filter. A CPI of 0 means no grades yet.
function summary(rows) {
  if (!rows.length) return "";
  const cpis = rows.map((r) => Number(r.cpi)).filter((v) => v > 0);
  const years = [...new Set(rows.map((r) => r.current_year).filter((y) => y !== null))].sort((a, b) => a - b);
  return `<div class="summary"><div class="card stat"><span>Average CPI</span><b class="big">${cpis.length ? (cpis.reduce((a, b) => a + b, 0) / cpis.length).toFixed(1) : "—"}</b><small>${cpis.length} of ${rows.length} have one</small></div>
    ${columns("Students by year", years.map((y) => [`Year ${y}`, rows.filter((r) => r.current_year === y).length]), "blue")}
    ${columns("CPI spread", CPI_BANDS.map(([name, from, to]) => [name, cpis.filter((v) => v >= from && v < to).length]), "teal")}</div>`;
}

const LIST_SHOW = {
  student_id: (v) => `<span class="avatar ${hue(v)}" aria-hidden="true">${esc(String(v).slice(-2))}</span>${esc(v)}`,
  current_year: (v) => (v === null ? cell(v) : chip(`Year ${v}`)),
  cpi: (v) => (Number(v) > 0 ? `<span class="meter"><span class="bar${Number(v) < 7 ? " low" : ""}"><i style="width:${Math.min(100, Number(v) * 10)}%"></i></span>${esc(v)}</span>` : '<i class="none">not yet</i>'),
};

export async function studentList(params = new URLSearchParams()) {
  const q = (params.get("q") ?? "").trim();
  const years = (await read("select distinct current_year y from student.student where invalid_at is null and current_year is not null order by 1")).map((r) => String(r.y));
  const year = years.includes(params.get("year")) ? params.get("year") : "";
  const rows = await read(`select s.student_id, p.name programme, s.current_year, s.current_term, s.cpi, s.synthetic
    from student.student s left join kb.programme p on p.id=s.programme_id where s.invalid_at is null
    and ($1 = '' or s.student_id ilike '%' || $1 || '%') and ($2 = '' or s.current_year::text = $2) order by s.student_id`,
  [q.replace(/[\\%_]/g, "\\$&"), year]);
  const filter = pills([["", "All"], ...years.map((y) => [y, `Year ${y}`])].map(([value, text]) => ({ text, on: value === year, href: href({ q, year: value }) })), "Year");
  return `<h2>Students <small>${rows.length}</small></h2><p class="sub">Choose a student to see everything held about them, and to change it.</p>
    ${summary(rows)}
    <form class="bar-form"><input type="hidden" name="year" value="${esc(year)}"><input type="search" name="q" value="${esc(q)}" autocomplete="off" placeholder="Search by student ID" aria-label="Search by student ID"><button>Search</button>${filter}</form>
    ${table(rows, ["student_id", "programme", "current_year", "current_term", "cpi", "synthetic"], (r) => href({ student: r.student_id }), LIST_SHOW)}`;
}

export async function studentView(id, tables, params = new URLSearchParams()) {
  // View-only: the viewer would refuse the change, so it is not offered.
  const editing = !process.env.VIEWER_READ_ONLY;
  const change = (kind, code) => href({ student: id, change: kind, code });
  const [student] = await read(`select s.*, p.name programme_name from student.student s left join kb.programme p on p.id=s.programme_id
    where s.student_id=$1 and s.invalid_at is null`, [id]);
  if (!student) return `<h2>No student ${esc(id)}</h2><p><a href="?">All students</a></p>`;

  const goals = await read(`select g.goal_id, coalesce(p.name, g.profile_ref) name, g.target_date from student.v_active_goal g
    left join kb.goal_profile p on p.id=g.profile_ref and p.invalid_at is null where g.student_id=$1`, [id]);
  const courses = await read(`select r.code, c.title, c.credits, r.status, r.term, r.grade, r.evidence_strength, r.source_type,
      case when c.invalid_at is not null then 'not in current catalogue since ' || c.invalid_at::date when c.code is null then 'not found' else 'current' end catalogue
    from student.course_record r left join kb.course c on c.code=r.code
    where r.student_id=$1 and r.invalid_at is null order by r.status, r.term, r.code`, [id]);
  const attempts = await read(`select a.attempt_id, a.valid_from recorded, i.course_code, i.topic, a.score, a.evidence_weight, a.origin
    from assessment.attempt a left join assessment.item i on i.item_id=a.item_id
    where a.student_id=$1 and a.invalid_at is null order by a.valid_from desc, a.attempt_id`, [id]);
  const external = await read("select source, skill_id, y score, w evidence_weight, observed_at from assessment.external_evidence where student_id=$1 order by observed_at desc", [id]);
  const mastery = await read(`select coalesce(s.name, m.skill_id) skill, m.p_mastery, m.level_estimate, m.has_practice, m.has_theory
    from student.v_mastery m left join kb.skill s on s.id=m.skill_id and s.invalid_at is null where m.student_id=$1 order by m.p_mastery desc nulls last, 1`, [id]);

  const [mine] = await read("select doc->'evidence' evidence from student.engine_doc where student_id=$1 and part='mastery' and invalid_at is null", [id]);
  const evidence = (mine?.evidence ?? []).filter((e) => !e.invalid_at).map((e) => ({ recorded: e.recorded_at, skill: e.skill_id ?? e.topic_id, correct: e.correct, total: e.total, source: String(e.evidence_id).split(":")[0] }))
    .sort((a, b) => String(b.recorded).localeCompare(String(a.recorded)));

  const names = new Map((await read("select id, name from kb.skill where invalid_at is null")).map((s) => [s.id, s.name]));
  const skillName = (v) => (names.has(v) ? `<span title="${esc(v)}">${esc(names.get(v))}</span>` : cell(v));

  const linked = [];
  const seen = new Set();
  for (const { from, to } of await links(tables)) {
    if (to.s !== "student" || to.t !== "student" || from.columns.length !== 1 || seen.has(`${from.s}.${from.t}.${from.columns}`)) continue;
    seen.add(`${from.s}.${from.t}.${from.columns}`);
    const [{ n }] = await read(`select count(*)::int n from ${qualified(from)} where ${ident(from.columns[0])}=$1`, [id]);
    if (n) linked.push(`<li><a href="${href({ s: from.s, t: from.t, f: JSON.stringify({ [from.columns[0]]: id }) })}">${esc(from.s)}.${esc(from.t)}</a> <small>${n} row${n === 1 ? "" : "s"}</small></li>`);
  }

  const [prefs] = await read("select doc->>'hours_per_week' hours from student.engine_doc where student_id=$1 and part='preferences' and invalid_at is null", [id]);
  const action = (kind) => (editing ? { href: change(kind), text: "Change" } : undefined);
  const goalNames = goals.map((g) => g.name).join("; ");
  const goalDates = goals.map((g) => g.target_date && `by ${friendly(String(g.target_date))}`).filter(Boolean).join("; ");
  const changeLink = (kind) => (editing ? `<a class="btn small" href="${change(kind)}">Change</a>` : "");
  const cpi = Number(student.cpi);
  const hero = `<div class="card hero"><span class="avatar large ${hue(id)}" aria-hidden="true">${esc(id.slice(-2))}</span>
    <div class="stat goal"><span>Goal</span><b>${esc(goalNames || "—")}</b>${goalDates ? `<small>${esc(goalDates)}</small>` : ""}${changeLink("goal")}</div>
    <div class="stat score"><span>CPI</span>${ring(cpi, 10, student.cpi ?? "—", `CPI ${student.cpi ?? "not set"} of 10`, "of 10")}${changeLink("cpi")}</div></div>`;
  const profile = `${hero}<div class="stats">${[
    card("Year and term", student.current_year && `Year ${student.current_year}`, student.current_term, action("year_term")),
    card("Study time", prefs?.hours && `${Number(prefs.hours)} h`, "a week", action("hours")),
  ].join("")}</div><p>${esc(student.programme_name ?? student.programme_id)} · Terms remaining: ${cell(student.terms_remaining)} ·
    <span title="evidence_strength">Evidence:</span> ${cell(student.evidence_strength)} · <span title="source_type">Source:</span> ${cell(student.source_type)} ·
    <a href="${href({ s: "student", t: "student", row: JSON.stringify({ student_id: id }) })}">Full record and history</a></p>`;

  const tone = { completed: "good", current: "", backlog: "bad" };
  const link = (r) => href({ s: "kb", t: "course", row: JSON.stringify({ code: r.code }) });
  const button = (kind, code, words) => `<a class="btn small" href="${change(kind, code)}">${words}</a>`;
  const courseShow = {
    status: (v) => badge(v, tone[v] ?? ""),
    catalogue: (v) => (v === "current" ? cell(v) : badge(v, "warn")),
    actions: (_, r) => `<span class="actions">${button("completed", r.code, "Passed")}${r.status === "backlog" ? button("clear_backlog", r.code, "Remove backlog") : button("backlog", r.code, "Failed")}</span>`,
  };
  const COLUMNS = ["code", "title", "credits", "status", "term", "grade", "evidence_strength", "source_type", "catalogue"];
  const open = courses.filter((r) => r.status === "current" || r.status === "backlog").map((r) => ({ ...r, actions: "" }));
  const done = courses.filter((r) => r.status !== "current" && r.status !== "backlog");
  const add = editing ? `<p class="actions"><a class="btn small" href="${change("completed")}">Add a passed course</a><a class="btn small" href="${change("backlog")}">Add a backlog</a></p>` : "";
  const courseTables = `<h4>This term</h4>${add}${table(open, editing ? [...COLUMNS.slice(0, 4), "actions", ...COLUMNS.slice(4)] : COLUMNS, link, courseShow)}
    <h4 id="completed">Completed</h4>${table(done, COLUMNS, link, courseShow)}`;
  const meter = (v) => (v === null || v === undefined ? cell(v) : `<span class="meter"><span class="bar"><i style="width:${Math.round(Math.min(1, Math.max(0, Number(v))) * 100)}%"></i></span><span class="pct">${Math.round(Number(v) * 100)}%</span></span>`);

  const scores = table(attempts.slice(0, SCORES_SHOWN), ["recorded", "course_code", "topic", "score", "evidence_weight", "origin"],
    (r) => href({ s: "assessment", t: "attempt", row: JSON.stringify({ attempt_id: String(r.attempt_id) }) }))
    + (attempts.length > SCORES_SHOWN ? `<p>Latest ${SCORES_SHOWN} of ${attempts.length}.</p>` : "")
    + (external.length ? `<p>External evidence</p>${table(external, ["source", "skill_id", "score", "evidence_weight", "observed_at"])}` : "");

  const jump = pills([["#profile", "Overview"], ["#courses", "This term"], ["#completed", "Completed"], ["#scores", "Scores and evidence"], ["#mastery", "Mastery"], ["#linked", "All records"]]
    .map(([to, text]) => ({ href: to, text })), "Jump to");
  const actions = editing ? `<span class="actions"><a class="btn" href="${href({ edit: id })}">More changes</a><a class="btn primary" href="${change("evidence")}">Add a skill score</a></span>` : "";
  const wanted = editing && params.get("change") ? await editForm(id, params.get("change"), Object.fromEntries(["code", "term", "value", "year"].filter((n) => params.has(n)).map((n) => [n, params.get(n)]))) : null;
  const panel = wanted ? drawer(wanted.title, `Student ${id}`, `${wanted.html}<p class="sub">Nothing is saved until you check it and press Apply.</p>`, href({ student: id })) : "";
  return `<p class="crumb"><a href="?">← All students</a></p>
    <div class="head"><div><h2>Student ${esc(id)} ${student.synthetic ? '<span class="badge">synthetic</span>' : ""}</h2></div>${actions}</div>
    ${jump}
    ${section("profile", "Profile", profile)}
    ${section("courses", `Courses <small>${courses.length}</small>`, courseTables)}
    ${section("mastery", `Mastery <small>${mastery.length} · computed from evidence, not edited here</small>`, table(mastery, ["skill", "p_mastery", "level_estimate", "has_practice", "has_theory"], undefined, { p_mastery: meter }))}
    ${section("scores", `Scores <small>${attempts.length}</small>`, scores)}
    ${section("evidence", `Evidence <small>${evidence.length}</small>`, table(evidence.slice(0, SCORES_SHOWN), ["recorded", "skill", "correct", "total", "source"], undefined, { skill: skillName }))}
    ${section("linked", "Everything linked to this student", linked.length ? `<ul>${linked.join("")}</ul>` : "<p>No linked records.</p>")}
    ${panel}`;
}
