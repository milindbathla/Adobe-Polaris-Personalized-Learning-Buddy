// One row: all values, earlier versions, and the rows it links to or is linked from.
import { columnsOf, ident, links, primaryKey, qualified, read } from "../db.mjs";
import { esc, friendly, href, isObject, text } from "../html.mjs";
import { pick } from "./table.mjs";

// Bookkeeping that changes with every version, so it is not a change in itself.
const BOOKKEEPING = ["version", "valid_from", "superseded_at", "superseded_txid"];
const shown = (v) => (v === null || v === undefined ? "<i>null</i>" : esc(text(v).slice(0, 300)));

/** The row addressed by primary key, or by physical position (ctid) in tables without one. */
export async function findRow(table, json) {
  const columns = await columnsOf(table);
  const key = primaryKey(columns);
  const allowed = key.length ? columns.map((c) => c.name) : table.k === "v" ? [] : ["ctid"];
  const wanted = pick(json, allowed);
  if (!wanted) return undefined;
  const where = wanted.map(([name], i) => `${name === "ctid" ? "ctid" : ident(name)} = $${i + 1}`).join(" and ");
  // A hand-edited address can hold a value of the wrong type; that is simply "not found".
  const rows = await read(`select * from ${qualified(table)} where ${where} limit 2`, wanted.map(([, v]) => String(v))).catch(() => []);
  return rows.length === 1 ? rows[0] : undefined;
}

async function history(table, row, tables, columns) {
  const key = primaryKey(columns);
  const past = tables.find((x) => x.s === table.s && x.t === `${table.t}_history`);
  if (!past || !key.length) return "<p>No history for this table.</p>";
  const where = key.map((name, i) => `h.${ident(name)} = c.${ident(name)} and c.${ident(name)}::text = $${i + 1}`).join(" and ");
  const old = await read(`select h.* from ${qualified(past)} h join ${qualified(table)} c on ${where} order by h.superseded_at, h.superseded_txid`,
    key.map((name) => text(row[name])));
  if (!old.length) return "<p>No earlier versions.</p>";
  const versions = [...old, row];
  return `<ol>${old.map((before, i) => {
    const after = versions[i + 1];
    const changes = columns.map((c) => c.name).filter((name) => !BOOKKEEPING.includes(name) && JSON.stringify(before[name]) !== JSON.stringify(after[name]));
    return `<li data-version>Replaced ${esc(friendly(String(before.superseded_at)))}${changes.length
      ? changes.map((name) => `<br><b>${esc(name)}</b>: ${shown(before[name])} → ${shown(after[name])}`).join("")
      : "<br>No field changes."}</li>`;
  }).join("")}</ol>`;
}

async function related(table, row, tables) {
  const all = await links(tables);
  const count = async (target, entries) => {
    const where = entries.map(([name], i) => `${ident(name)}::text = $${i + 1}`).join(" and ");
    return Number((await read(`select count(*) n from ${qualified(target)} where ${where}`, entries.map(([, v]) => v)))[0].n);
  };
  const out = [];
  for (const { from, to } of all) {
    for (const [here, there, outgoing] of [[from, to, true], [to, from, false]]) {
      if (here.s !== table.s || here.t !== table.t || here.columns.some((c) => row[c] === null || row[c] === undefined)) continue;
      const entries = there.columns.map((name, i) => [name, text(row[here.columns[i]])]);
      const n = await count(there, entries);
      if (!n && !outgoing) continue;
      const label = `${esc(there.s)}.${esc(there.t)}`;
      const values = entries.map(([name, v]) => `${esc(name)} = ${esc(v)}`).join(", ");
      const filtered = href({ s: there.s, t: there.t, f: JSON.stringify(Object.fromEntries(entries)) });
      out.push(`<li>${outgoing ? `${esc(here.columns.join(", "))} → ` : "Used by "}${n
        ? `<a href="${filtered}">${label}</a> <small>${values} · ${n} row${n === 1 ? "" : "s"}</small>`
        : `${label} <small>${values} · not found</small>`}</li>`);
    }
  }
  return out.length ? `<ul>${out.join("")}</ul>` : "<p>No linked records.</p>";
}

export async function rowView(table, row, tables, back) {
  const columns = await columnsOf(table);
  const fields = columns.map((c) => {
    const v = row[c.name];
    const value = v === null ? '<i class="none">—</i>' : isObject(v) ? `<pre>${esc(JSON.stringify(v, null, 2))}</pre>`
      : `<span title="${esc(String(v).slice(0, 400))}">${esc(friendly(String(v)))}</span>`;
    return `<dt>${esc(c.name)} <small>${esc(c.type)}</small></dt><dd>${value}</dd>`;
  }).join("");
  const editable = table.s === "kb" && table.t === "course" && row.invalid_at === null ? ` · <a href="${href({ edit_course: row.code })}">Edit this course</a>` : "";
  return `<h2>${esc(table.s)}.${esc(table.t)}</h2><p><a href="${back}">← Back to rows</a>${editable}</p><dl>${fields}</dl>
    <section id="links"><h3>Linked records</h3>${await related(table, row, tables)}</section>
    <section id="history"><h3>History</h3>${await history(table, row, tables, columns)}</section>`;
}
