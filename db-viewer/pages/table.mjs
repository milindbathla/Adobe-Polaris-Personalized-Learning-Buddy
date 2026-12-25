import { columnsOf, ident, primaryKey, qualified, read } from "../db.mjs";
import { esc, grid, href } from "../html.mjs";

const PAGE = 50;
const SEARCHABLE = /^(text|character|json)/;
const whole = (v) => Math.max(0, Math.floor(Number(v)) || 0);

/** A {column: value} object from the address bar, kept only if every name is a real column. */
export function pick(json, columns) {
  try {
    const value = JSON.parse(json);
    const entries = Object.entries(value ?? {});
    return entries.length && entries.every(([name]) => columns.includes(name)) ? entries : null;
  } catch {
    return null;
  }
}

export async function tableView(table, params) {
  const { s, t, k } = table;
  const columns = await columnsOf(table);
  const names = columns.map((c) => c.name);
  const key = primaryKey(columns);
  const q = params.get("q") ?? "";
  const o = names.includes(params.get("o")) ? params.get("o") : "";
  const d = o && params.get("d") === "desc" ? "desc" : "";
  const filter = pick(params.get("f"), names);
  const f = filter ? params.get("f") : "";
  const page = whole(params.get("p"));
  const state = { s, t, q, o, d, f };

  const args = [];
  const where = [];
  for (const [name, value] of filter ?? []) where.push(`${ident(name)}::text = $${args.push(String(value))}`);
  if (q) {
    const n = args.push(`%${q.replace(/[\\%_]/g, "\\$&")}%`);
    const text = columns.filter((c) => SEARCHABLE.test(c.type)).map((c) => `${ident(c.name)}::text ilike $${n}`);
    where.push(text.length ? `(${text.join(" or ")})` : `($${n}::text is null)`);
  }
  const clause = where.length ? `where ${where.join(" and ")}` : "";

  // The primary key keeps pages stable. Tables without one use the physical position, views all their columns.
  const stable = key.length ? key.map(ident) : k === "v" ? ["x::text"] : ["x.ctid"];
  const order = [o && `${ident(o)} ${d || "asc"} nulls last`, ...stable].filter(Boolean).join(", ");
  // Row addresses are read as text in the query, so they match what Postgres will compare against.
  const address = key.length ? key.map((name, i) => `x.${ident(name)}::text as "__k${i}"`) : k === "v" ? [] : [`x.ctid::text as "__ctid"`];
  const total = Number((await read(`select count(*) n from ${qualified(table)} x ${clause}`, args))[0].n);
  const rows = await read(`select ${["x.*", ...address].join(", ")} from ${qualified(table)} x ${clause} order by ${order}
    limit ${PAGE} offset $${args.length + 1}`, [...args, page * PAGE]);

  const link = (row, i) => {
    if (key.length) return href({ s, t, row: JSON.stringify(Object.fromEntries(key.map((name, j) => [name, row[`__k${j}`]]))) });
    if (k !== "v") return href({ s, t, row: JSON.stringify({ ctid: row.__ctid }) });
    return href({ ...state, n: String(page * PAGE + i) });
  };
  const head = (name) => {
    const next = o === name && !d ? "desc" : "";
    const mark = o === name ? (d ? " ▼" : " ▲") : "";
    return `<a href="${href({ ...state, o: name, d: next })}">${esc(name)}</a><small>${esc(columns.find((c) => c.name === name).type)}${mark}</small>`;
  };
  const pager = (p, label) => `<a href="${href({ ...state, p })}">${label}</a>`;

  return {
    // For views, whose rows have no key: the row at this position under the same order and search.
    rowAt: async (n) => (await read(`select x.* from ${qualified(table)} x ${clause} order by ${order} limit 1 offset $${args.length + 1}`, [...args, whole(n)]))[0],
    html: async () => `<h2>${esc(s)}.${esc(t)}</h2><form>${["s", "t", "o", "d", "f"].map((name) => `<input type="hidden" name="${name}" value="${esc(state[name])}">`).join("")}
      <input type="search" name="q" value="${esc(q)}" autocomplete="off" placeholder="Search text columns…" aria-label="Search text columns"> <button>Search</button></form>
      ${filter ? `<p>Showing ${filter.map(([name, value]) => `${esc(name)} = ${esc(value)}`).join(", ")}. <a href="${href({ s, t })}">Show all</a></p>` : ""}
      <p>${total} rows. Page ${page + 1}. ${page ? pager(page - 1, "Previous") : ""} ${(page + 1) * PAGE < total ? pager(page + 1, "Next") : ""}</p>
      <div class="raw">${grid(names, rows, { link, head })}</div>`,
  };
}
