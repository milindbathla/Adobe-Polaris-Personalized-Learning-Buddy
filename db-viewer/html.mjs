import { LOGO } from "./logo.mjs";
import { STYLE } from "./theme.mjs";

export const esc = (v) => String(v ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
export const href = (params) => "?" + esc(new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v !== undefined)).toString());
export const isObject = (v) => v !== null && typeof v === "object" && !Buffer.isBuffer(v);
export const text = (v) => (isObject(v) ? JSON.stringify(v) : String(v));

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const STAMP = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2})[\d:.]*(?:Z|[+-][\d:]+)?)?$/;
/** "2026-11-29 08:50:56+05:30" -> "29 Nov 2026, 08:50"; anything else unchanged. */
export const friendly = (value) => {
  const m = STAMP.exec(value);
  return m && MONTHS[m[2] - 1] ? `${Number(m[3])} ${MONTHS[m[2] - 1]} ${m[1]}${m[4] ? `, ${m[4]}` : ""}` : value;
};

/** "evidence_strength" -> "Evidence strength", for pages meant to be read rather than inspected. */
const WORDS = { cpi: "CPI", p_mastery: "Mastery", has_practice: "Practice", has_theory: "Theory" };
export const label = (name) => WORDS[name] ?? (name.charAt(0).toUpperCase() + name.slice(1)).replace(/_id$/, " ID").replace(/_/g, " ");

export function cell(v) {
  if (v === null || v === undefined || v === "") return '<i class="none">—</i>';
  if (typeof v === "boolean") return v ? "Yes" : "No";
  const full = text(v);
  const short = friendly(full);
  const shown = short.length > 80 ? `${short.slice(0, 80)}…` : short;
  return shown === full ? esc(full) : `<span title="${esc(full.slice(0, 400))}">${esc(shown)}</span>`;
}

/** A table whose rows come from objects; `link(row, i)` makes the whole row clickable. */
export function grid(names, rows, { link, head = (n) => `<span title="${esc(n)}">${esc(label(n))}</span>`, show = {} } = {}) {
  const body = rows.map((r, i) => {
    const to = link?.(r, i);
    return `<tr data-row${to ? ` data-href="${to}"` : ""}>${names.map((n, j) => {
      const value = show[n] ? show[n](r[n], r) : cell(r[n]);
      // Short codes and terms ("2024-ODD") stay on one line; prose wraps.
      const kind = typeof r[n] === "number" ? ' class="num"' : /^\S{1,24}$/.test(r[n]) ? ' class="tight"' : "";
      return `<td${kind}>${j === 0 && to ? `<a href="${to}" title="Open row">${value}</a>` : value}</td>`;
    }).join("")}</tr>`;
  }).join("");
  return `<div class="w"><table><thead><tr>${names.map((n) => `<th>${head(n)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>${
    rows.length ? "" : '<p class="empty">No rows to show.</p>'}`;
}

export const badge = (words, tone = "") => `<span class="badge ${tone}">${esc(words)}</span>`;

const SCHEMAS_FIRST = ["student", "assessment", "onboarding"];

function sidebar(tables, current) {
  const rank = (s) => (SCHEMAS_FIRST.includes(s) ? SCHEMAS_FIRST.indexOf(s) : SCHEMAS_FIRST.length);
  const schemas = [...new Set(tables.map((x) => x.s))].sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  return schemas.map((s) => {
    const own = tables.filter((x) => x.s === s);
    return `<details ${s === current?.s ? "open" : ""}><summary>${esc(s)} <small>${own.length}</small></summary>${own.map((x) =>
      `<a class="t${s === current?.s && x.t === current.t ? " on" : ""}" href="${href({ s, t: x.t })}">${esc(x.t)} <small>${
        x.k === "v" ? "view" : (x.n ?? "")}</small></a>`).join("")}</details>`;
  }).join("");
}

const PLACES = [["students", "Students", "?"], ["courses", "Courses", "?page=courses"], ["coverage", "Coverage", "?page=coverage"], ["metrics", "Metrics", "?page=metrics"], ["database", "Database", "?page=database"], ["changes", "Changes", "?page=changes"]];
const icon = (paths) => `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
const ICONS = {
  students: icon('<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6"/><path d="M16 4.8a3.5 3.5 0 010 6.4M18 14.5c2.1.8 3.5 2.8 3.5 5.5"/>'),
  courses: icon('<path d="M4 5a2 2 0 012-2h13v15H6a2 2 0 00-2 2z"/><path d="M4 20a2 2 0 002 1h13v-3"/>'),
  coverage: icon('<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>'),
  metrics: icon('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'),
  database: icon('<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>'),
  map: icon('<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="9" r="2.5"/><circle cx="9" cy="18" r="2.5"/><path d="M8.4 6.6l7.2 1.8M7 8.4l1.5 7.2M16 11l-5 5.5"/>'),
  changes: icon('<path d="M3 12a9 9 0 109-9 9 9 0 00-7 3.4M5 2v5h5"/><path d="M12 7v5l3.5 2"/>'),
  reset: icon('<path d="M4 4v6h6"/><path d="M5 15a8 8 0 101.5-8.5L4 10"/>'),
};
const GROUPS = { students: "Records", coverage: "Health", database: "Data" };
const MARK = `<img class="mark" src="${LOGO}" alt="" width="30" height="30">`;

/** The page around every view. `section` marks the sidebar; the table list is shown with the database pages only. */
export const layout = (tables, current, main, section = current ? "database" : "students") => {
  const here = (name) => (name === section ? ' aria-current="page"' : "");
  const body = section === "database" ? `<div class="db-area"><div class="tables card"><input id="filter" type="search" autocomplete="off" placeholder="Filter tables…" aria-label="Filter tables">${sidebar(tables, current)}</div><div>${main}</div></div>` : main;
  return `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Adobe Polaris · Admin</title><link rel="icon" href="${LOGO}"><style>${STYLE}</style><a class="skip" href="#main">Skip to content</a>
  <header class="top">${MARK}<b translate="no">Adobe Polaris</b><span class="pill">Admin</span><span class="right">${process.env.VIEWER_READ_ONLY ? '<span class="chip">View only</span>' : ""}<span class="chip">Synthetic students only</span></span></header>
  <div class="shell"><nav class="side" aria-label="Admin">${PLACES.map(([name, words, to]) => `${GROUPS[name] ? `<div class="group">${GROUPS[name]}</div>` : ""}<a href="${to}"${here(name)}>${words}${ICONS[name]}</a>${name === "database" ? `<a class="sub-place" href="?page=map">${ICONS.map}Map of tables</a>` : ""}`).join("")}<a class="last" href="/?page=reset"${here("reset")}>${ICONS.reset}Reset to base</a></nav>
  <main id="main" tabindex="-1"><div class="page">${body}</div></main></div><script>
  const box = document.getElementById("filter"), groups = [...document.querySelectorAll(".tables details")], opened = groups.map((g) => g.open);
  box?.addEventListener("input", () => {
    const wanted = box.value.trim().toLowerCase();
    groups.forEach((g, i) => {
      let hits = 0;
      for (const a of g.querySelectorAll("a")) { a.hidden = !(g.firstChild.textContent + "." + a.textContent).toLowerCase().includes(wanted); if (!a.hidden) hits++; }
      g.hidden = !hits;
      g.open = wanted ? true : opened[i];
    });
  });
  document.addEventListener("click", (event) => {
    const row = event.target.closest("tr[data-href]");
    if (row && !event.target.closest("a") && !String(getSelection())) location.search = row.dataset.href;
  });
  document.addEventListener("keydown", (event) => {
    const close = event.key === "Escape" && document.querySelector(".drawer .close");
    if (close) location.href = close.href;
  });
  </script>`;
};
