// Read-only browser view of a local database. Run: node server.mjs with DATABASE_URL set -> http://localhost:4000
import http from "node:http";
import connectionString from "pg-connection-string";
import { assertLocal, closePool, tableList } from "./db.mjs";
import { resetToBase } from "./base.mjs";
import { resetView } from "./pages/reset.mjs";
import { courseForm, editPost, studentForms } from "./pages/edit.mjs";
import { addCourseForm, reindexView } from "./pages/add_course.mjs";
import { changesView } from "./pages/changes.mjs";
import { clearChanges, resend } from "./reprocess.mjs";
import { esc, href, layout } from "./html.mjs";
import { coverageView } from "./pages/coverage.mjs";
import { metricsView } from "./pages/metrics.mjs";
import { findRow, rowView } from "./pages/row.mjs";
import { hue, pills } from "./ui.mjs";
import { coursesView } from "./pages/courses.mjs";
import { studentList, studentView } from "./pages/student.mjs";
import { mapView } from "./pages/map.mjs";
import { tableView } from "./pages/table.mjs";

const PORT = Number(process.env.PORT) || 4000;
// 127.0.0.1 on a developer machine; 0.0.0.0 inside a container, where Compose publishes to 127.0.0.1 only.
const HOST = process.env.HOST || "127.0.0.1";
assertLocal(process.env.DATABASE_URL);

const SCHEMAS = {
  student: "Profiles, courses, notes", assessment: "Questions, attempts, mastery", onboarding: "Sign-up answers and uploads",
  ingest: "Data load runs", kb: "Courses, skills, rules", orchestrator: "Chats, memory, audit", public: "Shared", teachback: "Teach-back sessions",
};

function schemaCards(tables) {
  const counts = new Map();
  for (const { s } of tables) counts.set(s, (counts.get(s) ?? 0) + 1);
  const top = Math.max(1, ...counts.values());
  const rank = (s) => (Object.keys(SCHEMAS).indexOf(s) + 1 || 99);
  return `<div class="schemas">${[...counts].sort(([a], [b]) => rank(a) - rank(b)).map(([name, n]) => `<div class="card ${hue(name)}"><b>${esc(name)}</b><small>${esc(SCHEMAS[name] ?? "")}</small>
    <strong>${n}</strong> <small>tables and views</small><span class="bar"><i style="width:${Math.max(4, Math.round((100 * n) / top))}%"></i></span></div>`).join("")}</div>`;
}

async function page(params, tables) {
  const table = tables.find((x) => x.s === params.get("s") && x.t === params.get("t"));
  if (table) {
    const back = href({ s: table.s, t: table.t });
    const view = await tableView(table, params);
    if (params.has("row")) {
      const row = await findRow(table, params.get("row"));
      return [table, row ? await rowView(table, row, tables, back) : `<h2>Row not found</h2><p>It may have changed. <a href="${back}">Back to rows</a></p>`];
    }
    if (params.has("n") && table.k === "v") {
      const row = await view.rowAt(params.get("n"));
      if (row) return [table, await rowView(table, row, tables, back)];
    }
    return [table, await view.html()];
  }
  if (params.get("page") === "database") return [undefined, `<h2>Database</h2>${pills([{ href: "?page=database", text: "Tables", on: true }, { href: "?page=map", text: "Map" }], "Database view")}<p class="sub">Every table, read only. Choose one on the left.</p>${schemaCards(tables)}`];
  if (params.get("edit")) return [undefined, await studentForms(params.get("edit"))];
  if (params.get("edit_course")) return [undefined, await courseForm(params.get("edit_course"))];
  if (params.get("page") === "courses") return [undefined, await coursesView(params)];
  if (params.get("page") === "changes") return [undefined, changesView()];
  if (params.get("page") === "add_course") return [undefined, params.get("reindex") ? await reindexView(params.get("reindex")) : await addCourseForm()];
  if (params.get("page") === "reset") return [undefined, await resetView()];
  if (params.get("page") === "map") return [undefined, await mapView(tables, params.has("history"))];
  if (params.get("page") === "coverage") return [undefined, await coverageView()];
  if (params.get("page") === "metrics") return [undefined, await metricsView(params)];
  if (params.get("student")) return [undefined, await studentView(params.get("student"), tables, params)];
  return [undefined, await studentList(params)];
}

// Which place in the sidebar a page belongs to.
function sectionOf(params, current) {
  const name = params.get("page");
  if (current || name === "database" || name === "map") return "database";
  if (name === "courses" || name === "add_course" || params.get("edit_course")) return "courses";
  return ["coverage", "changes", "reset", "metrics"].includes(name) ? name : "students";
}

// While the database is being swapped, no other request may open a connection to it.
let resetting = false;

async function form(req) {
  let body = "";
  for await (const chunk of req) {
    body += chunk;
    if (body.length > 100000) throw new Error("Request too large");
  }
  return new URLSearchParams(body);
}

async function reset(fields) {
  const confirm = fields.get("confirm");
  const target = connectionString.parse(process.env.DATABASE_URL).database;
  if (confirm !== target) return `<p>The name does not match. Nothing was changed.</p>`;
  resetting = true;
  try {
    await closePool();
    await resetToBase();
    clearChanges(); // the edits it describes are gone with the data
    return `<h2>Reset done</h2><p>The database is back to the base. The replaced data is kept as ${esc(target)}_before_reset. Start the app's services again.</p>`;
  } catch (e) {
    return `<h2>Reset not done</h2><pre>${esc(e.message)}</pre>`;
  } finally {
    resetting = false;
  }
}

http.createServer(async (req, res) => {
  try {
    // Reject other host names so web pages cannot reach this through DNS rebinding.
    if (![`localhost:${PORT}`, `127.0.0.1:${PORT}`].includes(req.headers.host)) return res.writeHead(403).end();
    if (resetting) return res.writeHead(503, { "content-type": "text/plain" }).end("A reset is in progress. Reload in a moment.");
    const url = new URL(req.url, "http://localhost");
    let notice;
    if (req.method === "POST") {
      // Only a form on this viewer may change data.
      if (req.headers.origin !== `http://${req.headers.host}`) return res.writeHead(403).end();
      // For looking at a database the app is not running on: its gateway would apply edits somewhere else.
      if (process.env.VIEWER_READ_ONLY) return res.writeHead(403, { "content-type": "text/plain" }).end("This viewer is view only. Nothing was changed.");
      if (url.pathname === "/reset") notice = await reset(await form(req));
      else if (url.pathname === "/edit") notice = await editPost(await form(req));
      else if (url.pathname === "/resend") {
        await resend((await form(req)).get("event_id"));
        // Redirect, so refreshing the page that follows does not send the change again.
        return res.writeHead(303, { location: "/?page=changes" }).end();
      }
      else return res.writeHead(404).end();
    }
    const params = url.searchParams;
    const tables = await tableList();
    let current, main;
    try {
      // Edit results carry their own way back; the reset message does not.
      [current, main] = notice ? [undefined, url.pathname === "/reset" ? `${notice}<p><a href="/?">Students</a></p>` : notice] : await page(params, tables);
    } catch (e) {
      // An empty or partly loaded database must still show the table list, not a blank error.
      console.error(e);
      main = `<h2>This page could not be built</h2><p>The data or table it needs may not be loaded yet.</p><pre>${esc(e.message)}</pre>`;
    }
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" }).end(layout(tables, current, main, sectionOf(params, current)));
  } catch (e) {
    res.writeHead(500, { "content-type": "text/plain" }).end(e.message);
  }
}).listen(PORT, HOST, () => console.log(`http://localhost:${PORT}`));
