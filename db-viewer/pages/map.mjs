// The whole database on one picture: a box per schema, a block per table, a line per link. Drawn as SVG here,
// with no library, so nothing is fetched from outside.
import { links, matchedLinks } from "../db.mjs";
import { esc, href } from "../html.mjs";
import { pills } from "../ui.mjs";

// COLUMN_GAP leaves room for the lines between tables of one schema.
const W = 232, H = 30, GAP = 10, COLUMN_GAP = 56, PAD = 14, HEAD = 34, BOX_GAP = 46;
const id = (x) => `${x.s}.${x.t}`;
const short = (name) => (name.length > 27 ? `${name.slice(0, 26)}…` : name);
// Nearly every table records which load wrote it; drawn all the time, those lines bury the real structure.
const LOAD_LOG = "ingest.ingest_run";
const count = (n) => (n === undefined ? "view" : n >= 10000 ? `${Math.round(n / 1000)}k` : String(n));

/** Schema boxes: the largest one on the right, the rest stacked into two columns on the left. */
function layout(tables) {
  const groups = [...new Set(tables.map((x) => x.s))].map((s) => {
    const own = tables.filter((x) => x.s === s);
    const cols = own.length <= 14 ? 1 : own.length <= 34 ? 2 : Math.min(5, Math.ceil(own.length / 18));
    const rows = Math.ceil(own.length / cols);
    return { s, own, cols, rows, w: PAD * 2 + cols * W + (cols - 1) * COLUMN_GAP, h: HEAD + PAD + rows * (H + GAP) };
  }).sort((a, b) => b.own.length - a.own.length || a.s.localeCompare(b.s));
  const [largest, ...rest] = groups;
  const columns = [{ w: 0, h: 0, items: [] }, { w: 0, h: 0, items: [] }];
  for (const group of rest) {
    const column = columns[0].h <= columns[1].h ? columns[0] : columns[1];
    column.items.push(group);
    column.w = Math.max(column.w, group.w);
    column.h += group.h + BOX_GAP;
  }
  if (largest) columns.push({ w: largest.w, h: largest.h, items: [largest] });
  let x = 0, height = 0;
  const boxes = [], at = new Map();
  for (const column of columns.filter((c) => c.items.length)) {
    let y = 0;
    for (const group of column.items) {
      boxes.push({ ...group, x, y });
      group.own.forEach((table, i) => at.set(id(table), {
        table, x: x + PAD + Math.floor(i / group.rows) * (W + COLUMN_GAP), y: y + HEAD + (i % group.rows) * (H + GAP),
      }));
      y += group.h + BOX_GAP;
    }
    height = Math.max(height, y - BOX_GAP);
    x += column.w + BOX_GAP * 2;
  }
  return { boxes, at, width: x - BOX_GAP * 2, height };
}

/** How much one wheel step changes the view's width: in step with the distance scrolled, never a jump. */
export function zoomFactor(deltaY, deltaMode, pinch) {
  const pixels = deltaY * (deltaMode === 1 ? 16 : deltaMode === 2 ? 400 : 1);
  return Math.exp(Math.max(-0.18, Math.min(0.18, pixels * (pinch ? 0.01 : 0.0015))));
}

/** A curve between the facing sides of two tables; tables in the same column loop out to the right. */
function curve(a, b) {
  const y1 = a.y + H / 2, y2 = b.y + H / 2;
  if (a.x === b.x) {
    const edge = a.x + W, bow = edge + 18 + Math.min(34, Math.abs(y2 - y1) / 12);
    return `M${edge},${y1} C${bow},${y1} ${bow},${y2} ${edge},${y2}`;
  }
  const right = a.x < b.x;
  const x1 = right ? a.x + W : a.x, x2 = right ? b.x : b.x + W;
  const pull = (right ? 1 : -1) * Math.max(40, Math.abs(x2 - x1) / 3);
  return `M${x1},${y1} C${x1 + pull},${y1} ${x2 - pull},${y2} ${x2},${y2}`;
}

export async function mapView(tables, history) {
  const shown = tables.filter((x) => history || !x.t.endsWith("_history"));
  if (!shown.length) return "<h2>Map</h2><p>There are no tables in this database.</p>";
  const { boxes, at, width, height } = layout(shown);
  // One line per pair of tables; a foreign key takes precedence over a link the viewer found.
  const pairs = new Map();
  for (const l of [...(await links(tables)), ...(await matchedLinks())]) {
    const a = id(l.from), b = id(l.to);
    if (a === b || !at.has(a) || !at.has(b)) continue;
    const columns = `${l.from.columns.join(", ")} → ${l.to.columns.join(", ")}`;
    const known = pairs.get(`${a}>${b}`);
    if (!known) pairs.set(`${a}>${b}`, { a, b, declared: Boolean(l.declared), columns: [columns] });
    else if (!known.columns.includes(columns)) known.columns.push(columns);
  }
  const edges = [...pairs.values()];

  const lines = edges.map((l) => `<path class="edge${l.declared ? " declared" : ""}${l.b === LOAD_LOG ? " quiet" : ""}" data-from="${esc(l.a)}" data-to="${esc(l.b)}" data-columns="${esc(l.columns.join("; "))}" d="${curve(at.get(l.a), at.get(l.b))}" marker-end="url(#arrow)"/>`).join("");
  const frames = boxes.map((g) => `<g class="frame" data-schema="${esc(g.s)}"><rect class="schema" x="${g.x}" y="${g.y}" width="${g.w}" height="${g.h}" rx="12"/><text class="schema-name" x="${g.x + PAD}" y="${g.y + 22}">${esc(g.s)} · ${g.own.length}</text></g>`).join("");
  const blocks = [...at.entries()].map(([name, { table, x, y }]) => `<a class="node${table.n === 0 ? " empty-table" : ""}" href="${href({ s: table.s, t: table.t })}" data-table="${esc(name)}" data-rows="${esc(count(table.n))}" transform="translate(${x},${y})"><title>${esc(name)}</title><rect width="${W}" height="${H}" rx="7"/><text x="10" y="19">${esc(short(table.t))}</text><text class="rows" x="${W - 10}" y="19">${count(table.n)}</text></a>`).join("");

  return `<div class="map"><h2>Map</h2>${pills([{ href: "?page=database", text: "Tables" }, { href: "?page=map", text: "Map", on: true }], "Database view")}
    <p class="sub">${shown.length} tables and views, ${edges.length} links. Point at a table to trace its links; click it to list them. Drag the background to move around, drag a schema box to rearrange it, scroll or pinch to zoom.${edges.some((l) => l.b === LOAD_LOG) ? " Links to the data-load log (ingest_run) show only for a clicked table." : ""}</p>
    <div class="tools"><input type="search" id="find" autocomplete="off" placeholder="Find a table…" aria-label="Find a table on the map">
      <button type="button" data-zoom="0.8" aria-label="Zoom in">+</button><button type="button" data-zoom="1.25" aria-label="Zoom out">−</button><button type="button" id="unmove">Reset layout</button><button type="button" id="full">Full screen</button>
      <a href="${href(history ? { page: "map" } : { page: "map", history: "1" })}">${history ? "Hide history tables" : "Show history tables"}</a>
      <span class="key"><svg width="34" height="8"><line class="edge" x1="0" y1="4" x2="34" y2="4"/></svg> foreign key set in the database <svg width="34" height="8"><line class="edge declared" x1="0" y1="4" x2="34" y2="4"/></svg> matching values, found by the viewer</span></div>
    <div class="stage"><svg id="graph" preserveAspectRatio="xMinYMin meet" viewBox="-20 -20 ${width + 90} ${height + 40}" role="group" aria-label="Map of tables and their links">
      <defs><marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L8,4 L0,8 z" fill="context-stroke"/></marker></defs>
      ${frames}<g id="under">${lines}</g>${blocks}<g id="over"></g></svg>
      <aside id="info" class="card" aria-live="polite" hidden></aside></div></div>
  <script>
  const graph = document.getElementById("graph"), info = document.getElementById("info");
  const nodes = [...graph.querySelectorAll(".node")], edges = [...graph.querySelectorAll("path.edge")];
  const all = graph.viewBox.baseVal, start = { x: all.x, y: all.y, w: all.width, h: all.height };
  let view = { ...start }, drag = null, moved = false;
  const draw = () => graph.setAttribute("viewBox", [view.x, view.y, view.w, view.h].join(" "));
  const point = (event) => new DOMPoint(event.clientX, event.clientY).matrixTransform(graph.getScreenCTM().inverse());
  // The whole map is unreadable in a narrow pane, so there it opens zoomed in on its first corner.
  const readable = () => { const w = Math.min(start.w, Math.max(520, graph.clientWidth * 1.4)); return { w, h: w * graph.clientHeight / graph.clientWidth }; };
  if (graph.clientWidth < 800) { view = { x: start.x, y: start.y, ...readable() }; draw(); }
  function zoom(factor, at = { x: view.x + view.w / 2, y: view.y + view.h / 2 }) {
    const w = Math.min(start.w * 1.5, Math.max(300, view.w * factor)), f = w / view.w;
    view = { x: at.x - (at.x - view.x) * f, y: at.y - (at.y - view.y) * f, w, h: view.h * f };
    draw();
  }
  ${zoomFactor}
  graph.addEventListener("wheel", (event) => { event.preventDefault(); zoom(zoomFactor(event.deltaY, event.deltaMode, event.ctrlKey), point(event)); }, { passive: false });

  // Schema boxes can be moved. Each keeps an offset from where it was drawn; its tables and their lines follow.
  const W = ${W}, H = ${H}, STORE = "viewer:map-layout";
  ${curve}
  const schemaOf = (name) => name.split(".")[0];
  const home = new Map(nodes.map((n) => { const [x, y] = n.getAttribute("transform").match(/-?[\\d.]+/g).map(Number); return [n.dataset.table, { x, y }]; }));
  const frames = [...graph.querySelectorAll(".frame")];
  let offsets = {}, held = null;
  try { offsets = JSON.parse(localStorage.getItem(STORE)) ?? {}; } catch {}
  const offset = (schema) => offsets[schema] ?? { dx: 0, dy: 0 };
  const where = (name) => { const at = home.get(name), by = offset(schemaOf(name)); return { x: at.x + by.dx, y: at.y + by.dy }; };
  function place() {
    for (const f of frames) { const by = offset(f.dataset.schema); f.setAttribute("transform", "translate(" + by.dx + "," + by.dy + ")"); }
    for (const n of nodes) { const at = where(n.dataset.table); n.setAttribute("transform", "translate(" + at.x + "," + at.y + ")"); }
    for (const e of edges) e.setAttribute("d", curve(where(e.dataset.from), where(e.dataset.to)));
  }
  const keep = () => { try { localStorage.setItem(STORE, JSON.stringify(offsets)); } catch {} };
  place();
  graph.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    held = event.target.closest(".frame")?.dataset.schema ?? null;
    drag = point(event); moved = false;
  });
  addEventListener("pointermove", (event) => {
    if (!drag) return;
    const now = point(event), dx = now.x - drag.x, dy = now.y - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > view.w / 300) moved = true;
    if (held) {
      const by = offset(held);
      offsets[held] = { dx: by.dx + dx, dy: by.dy + dy };
      drag = now; place(); return;
    }
    view.x -= dx; view.y -= dy; draw();
  });
  addEventListener("pointerup", () => { if (held) keep(); drag = null; held = null; });

  const line = (parent, tag, words) => { const e = parent.appendChild(document.createElement(tag)); e.textContent = words; return e; };
  // Traced lines are drawn on top, so they are not lost behind the tables they pass.
  const under = document.getElementById("under"), over = document.getElementById("over");
  function trace(name) {
    graph.classList.toggle("peeking", Boolean(name));
    for (const e of edges) {
      const hit = Boolean(name) && (e.dataset.from === name || e.dataset.to === name);
      e.classList.toggle("hover", hit);
      (hit || e.classList.contains("on") ? over : under).appendChild(e);
    }
  }
  for (const node of nodes) {
    node.addEventListener("pointerenter", () => trace(node.dataset.table));
    node.addEventListener("focus", () => trace(node.dataset.table));
    node.addEventListener("pointerleave", () => trace(null));
    node.addEventListener("blur", () => trace(null));
  }
  function select(node) {
    graph.classList.toggle("picking", Boolean(node));
    const name = node?.dataset.table, near = new Set([name]);
    for (const e of edges) {
      const on = Boolean(node) && (e.dataset.from === name || e.dataset.to === name);
      e.classList.toggle("on", on);
      if (on) near.add(e.dataset.from).add(e.dataset.to);
      (on ? over : under).appendChild(e);
    }
    for (const n of nodes) { n.classList.toggle("on", Boolean(node) && near.has(n.dataset.table)); n.classList.toggle("picked", n === node); }
    info.hidden = !node;
    info.replaceChildren();
    if (!node) return;
    line(info, "h3", name);
    line(info, "p", node.dataset.rows === "view" ? "A view" : node.dataset.rows + " rows");
    const open = line(info, "a", "Open table →");
    open.setAttribute("href", node.getAttribute("href"));
    for (const [title, mine, other] of [["Points to", "from", "to"], ["Used by", "to", "from"]]) {
      const found = edges.filter((e) => e.dataset[mine] === name);
      line(info, "h4", title + " (" + found.length + ")");
      const list = info.appendChild(document.createElement("ul"));
      for (const e of found) {
        const button = list.appendChild(document.createElement("li")).appendChild(document.createElement("button"));
        button.type = "button";
        button.className = "plain";
        button.textContent = e.dataset[other];
        button.title = e.dataset.columns;
        button.onclick = () => go(nodes.find((n) => n.dataset.table === e.dataset[other]));
      }
    }
  }
  function go(node) {
    if (!node) return;
    const [x, y] = node.getAttribute("transform").match(/-?[\\d.]+/g).map(Number);
    const { w, h } = readable();
    view = { x: x + ${W / 2} - w / 2, y: y + ${H / 2} - h / 2, w, h };
    draw();
    select(node);
  }
  graph.addEventListener("click", (event) => {
    const node = event.target.closest(".node");
    if (node) event.preventDefault();
    if (!moved) select(node);
  });
  for (const button of document.querySelectorAll("[data-zoom]")) button.onclick = () => zoom(Number(button.dataset.zoom));
  // Fits the whole map in the window.
  const fit = () => { const box = graph.getBBox(); view = { x: box.x - 20, y: box.y - 20, w: box.width + 40, h: box.height + 40 }; draw(); select(null); };
  document.getElementById("unmove").onclick = () => { offsets = {}; keep(); place(); fit(); };
  const map = document.querySelector(".map"), full = document.getElementById("full");
  function setFull(on) {
    map.classList.toggle("full", on);
    full.textContent = on ? "Exit full screen" : "Full screen";
    if (on) map.requestFullscreen?.().catch(() => {});
    else if (document.fullscreenElement) document.exitFullscreen();
  }
  full.onclick = () => setFull(!map.classList.contains("full"));
  document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && map.classList.contains("full")) setFull(false); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && map.classList.contains("full")) setFull(false); });
  document.getElementById("find").addEventListener("input", (event) => {
    const wanted = event.target.value.trim().toLowerCase();
    if (!wanted) return select(null);
    go(nodes.find((n) => n.dataset.table.split(".")[1] === wanted) ?? nodes.find((n) => n.dataset.table.includes(wanted)));
  });
  </script>`;
}
