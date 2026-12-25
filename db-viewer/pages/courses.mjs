// The current course catalogue. Editing goes through the existing edit forms.
import { read } from "../db.mjs";
import { cell, esc, grid, href } from "../html.mjs";
import { chip, hue } from "../ui.mjs";

const PAGE = 50;

export async function coursesView(params) {
  const editing = !process.env.VIEWER_READ_ONLY;
  const q = (params.get("q") ?? "").trim();
  const depts = (await read("select distinct dept from kb.course where invalid_at is null and dept <> '' order by 1")).map((r) => r.dept);
  const dept = depts.includes(params.get("dept")) ? params.get("dept") : "";
  const page = Math.max(0, Math.floor(Number(params.get("p"))) || 0);
  const where = "from kb.course where invalid_at is null and ($1 = '' or code ilike '%' || $1 || '%' or title ilike '%' || $1 || '%') and ($2 = '' or dept = $2)";
  const args = [q.replace(/[\\%_]/g, "\\$&"), dept];
  const [{ n }] = await read(`select count(*)::int n ${where}`, args);
  const rows = await read(`select code, title, credits, dept, type ${where} order by code limit ${PAGE} offset $3`, [...args, page * PAGE]);
  const link = (r) => (editing ? href({ edit_course: r.code }) : href({ s: "kb", t: "course", row: JSON.stringify({ code: r.code }) }));
  const pager = (to, words) => `<a class="btn small" href="${href({ page: "courses", q, dept, p: String(to) })}">${words}</a>`;
  const tag = (v) => (v ? chip(v) : cell(v));
  const show = {
    code: (v, r) => `<span class="edge-hue ${hue(r.dept)}">${cell(v)}</span>`,
    credits: (v) => (v === null ? cell(v) : `<span class="boxed">${esc(v)}</span>`),
    dept: tag, type: tag,
  };
  return `<div class="head"><div><h2>Courses</h2><p class="sub">${n} courses. Choose one to ${editing ? "change its title or credits" : "see it"}.</p></div>${
    editing ? '<a class="btn primary" href="?page=add_course">Add a course</a>' : ""}</div>
    <form class="bar-form"><input type="hidden" name="page" value="courses"><input type="search" name="q" value="${esc(q)}" autocomplete="off" placeholder="Search code or title" aria-label="Search code or title">
      <select name="dept" aria-label="Department"><option value="">All departments</option>${depts.map((d) => `<option${d === dept ? " selected" : ""}>${esc(d)}</option>`).join("")}</select><button>Search</button></form>
    ${grid(["code", "title", "credits", "dept", "type"], rows, { link, show })}
    <p class="actions">${page ? pager(page - 1, "Previous") : ""}${(page + 1) * PAGE < n ? pager(page + 1, "Next") : ""}</p>`;
}
