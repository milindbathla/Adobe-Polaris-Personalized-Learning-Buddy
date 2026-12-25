// Data held against the PS targets (section 2.1 and 4). Targets are the PS's examples.
import { read } from "../db.mjs";
import { badge, esc } from "../html.mjs";
import { ring } from "../ui.mjs";

const one = async (sql, args) => Number((await read(sql, args))[0].n);

const status = (n, min, max) => (n < min ? "below target" : max && n > max ? "above target" : "meets target");

const TONE = { "below target": ["warn", "Below target"], "meets target": ["good", "Meets target"], "above target": ["good", "Above target"] };

// One card per measure. The bar fills towards the lower end of the target.
function row(label, key, n, source, [min, max] = [], targets) {
  const [tone, words] = min ? TONE[status(n, min, max)] : [];
  if (min) targets.push({ label, n, met: n >= min });
  return `<div class="card stat" data-tone="${tone ?? "plain"}"><span>${label}</span><b data-measure="${esc(key)}">${n}</b>${min ? `<small>target ${min}${max ? `–${max}` : " or more"}</small>
    <span class="bar${n < min ? " low" : ""}"><i style="width:${Math.round(Math.min(1, n / min) * 100)}%"></i></span>${badge(words, tone)}` : "<small>no target</small>"}<small>Counted from ${esc(source)}</small></div>`;
}

const block = (title, cards) => `<h3>${title}</h3><div class="stats">${cards.join("")}</div>`;

export async function coverageView() {
  const programmes = await read(`select s.programme_id id, p.name, count(*)::int students from student.student s
    left join kb.programme p on p.id=s.programme_id where s.invalid_at is null group by 1,2 order by 3 desc, 1`);
  const blocks = [];
  const targets = [];
  for (const { id, name, students } of programmes) {
    // No programme-to-course table was found, so the department code is taken from the programme id.
    const dept = String(id).split("_").slice(1).join("_");
    const courses = "kb.course c where c.dept=$1 and c.invalid_at is null";
    const where = `kb.course where dept = '${dept}', invalid_at is null`;
    blocks.push(block(`${esc(name ?? id)} <small>${students} student${students === 1 ? "" : "s"}</small>`, [
      row("Courses", `courses:${id}`, await one(`select count(*) n from ${courses}`, [dept]), where, [20, 40], targets),
      row("Courses with skills", `with_skills:${id}`, await one(`select count(*) n from ${courses} and exists (select 1 from kb.course_skill_mapping m where m.course_code=c.code and m.invalid_at is null)`, [dept]), "those courses with a row in kb.course_skill_mapping"),
      row("Courses with topics", `with_topics:${id}`, await one(`select count(*) n from ${courses} and exists (select 1 from kb.topic t where t.course_code=c.code and t.invalid_at is null)`, [dept]), "those courses with a row in kb.topic"),
      row("Modules or lessons", `topics:${id}`, await one(`select count(*) n from kb.topic t join kb.course c on c.code=t.course_code where c.dept=$1 and c.invalid_at is null and t.invalid_at is null`, [dept]), "kb.topic rows for those courses", [100, 300], targets),
    ]));
  }
  const all = (table) => one(`select count(*) n from ${table} where invalid_at is null`);
  blocks.push(block("Whole database", [
    row("Skills", "skills", await all("kb.skill"), "kb.skill, invalid_at is null", [20, 30], targets),
    row("Course skills", "course_skills", await all("kb.course_skill"), "kb.course_skill, a separate, finer list"),
    row("Assessment items", "items", await all("assessment.item"), "assessment.item, invalid_at is null", [100], targets),
    row("Source questions", "source_questions", await all("kb.source_question"), "kb.source_question, not added to the items", [100], targets),
    row("Student profiles", "students", await all("student.student"), "student.student, invalid_at is null", [50], targets),
  ]));
  const met = targets.filter((t) => t.met).length;
  const short = targets.filter((t) => !t.met).map((t) => `${t.label} (${t.n})`).join(" · ");
  const total = `<div class="card total">${ring(met, targets.length, `${met}/${targets.length}`, `${met} of ${targets.length} data targets met`)}
    <div><b>${met} of ${targets.length} data targets met</b><small>${short ? `Short: ${esc(short)}` : "Nothing is short"}</small></div></div>`;
  return `<h2>Coverage</h2><p>Targets are the examples in the problem statement, for one or two programmes covered in depth.</p>${total}${blocks.join("")}`;
}
