// Every database access. Read-only: nothing here may change data or schema.
import pg from "pg";
import connectionString from "pg-connection-string";

// Show dates and times exactly as Postgres writes them.
for (const oid of [1082, 1114, 1184]) pg.types.setTypeParser(oid, (v) => v);

// Reset swaps the database underneath: the pool is closed first and reopened by the next query.
export async function closePool() {
  const old = pool;
  pool = undefined;
  counted = { at: 0, counts: new Map() };
  matches = { at: 0, found: [] };
  await old?.end();
}

/** Refuses anything but this machine or the Compose database, so a shared remote database is never read. */
export function assertLocal(url) {
  const host = url ? connectionString.parse(url).host : "";
  if (!host || !(host.startsWith("/") || ["localhost", "127.0.0.1", "db"].includes(host)))
    throw new Error("Refusing: DATABASE_URL must point at a local socket, localhost or the Compose host db");
}

let pool;
export async function read(sql, params) {
  if (!pool) {
    assertLocal(process.env.DATABASE_URL);
    pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 4, statement_timeout: 10000 });
  }
  const client = await pool.connect();
  try {
    await client.query("begin read only");
    return (await client.query(sql, params)).rows;
  } finally {
    await client.query("rollback");
    client.release();
  }
}

/** The one path that changes rows directly (course edits). Everything else reads, or goes through the app. */
export async function write(sql, params) {
  await read("select 1"); // makes sure the pool exists and the database is local
  const client = await pool.connect();
  try {
    await client.query("begin");
    const result = await client.query(sql, params);
    await client.query("commit");
    return result.rowCount;
  } catch (error) {
    await client.query("rollback");
    throw error;
  } finally {
    client.release();
  }
}

export const ident = (s) => '"' + String(s).replaceAll('"', '""') + '"';
export const qualified = ({ s, t }) => `${ident(s)}.${ident(t)}`;

let counted = { at: 0, counts: new Map() };
async function exactCounts(tables) {
  if (Date.now() - counted.at < 60000) return counted.counts;
  const sql = tables.filter((x) => x.k !== "v").map((x) => `select ${Number(x.oid)} oid, count(*) n from ${qualified(x)}`).join(" union all ");
  // Counts are a convenience: if they time out, the list still loads without them.
  const rows = sql ? await read(sql).catch(() => []) : [];
  counted = { at: Date.now(), counts: new Map(rows.map((r) => [Number(r.oid), Number(r.n)])) };
  return counted.counts;
}

export async function tableList() {
  const tables = await read(`select n.nspname s, c.relname t, c.relkind k, c.oid
    from pg_class c join pg_namespace n on n.oid=c.relnamespace
    where c.relkind in ('r','p','v','m') and n.nspname !~ '^pg_' and n.nspname <> 'information_schema' order by 1,2`);
  const counts = await exactCounts(tables);
  return tables.map((x) => ({ ...x, n: counts.get(Number(x.oid)) }));
}

export const columnsOf = ({ oid }) => read(`select a.attname name, format_type(a.atttypid, a.atttypmod) type,
    array_position(i.indkey::int2[], a.attnum) pk
  from pg_attribute a left join pg_index i on i.indrelid=a.attrelid and i.indisprimary
  where a.attrelid=$1 and a.attnum>0 and not a.attisdropped order by a.attnum`, [oid]);

export const primaryKey = (columns) => columns.filter((c) => c.pk !== null).sort((a, b) => a.pk - b.pk).map((c) => c.name);

// Links the database has no foreign key for. Each was matched against the data when it was added.
const DECLARED = [
  ["student.course_record.code", "kb.course.code"],
  ["kb.course_skill_mapping.course_code", "kb.course.code"],
  ["kb.course_skill_mapping.skill_id", "kb.course_skill.id"],
  ["student.v_mastery.skill_id", "kb.skill.id"],
  ["assessment.attempt.item_id", "assessment.item.item_id"],
  ["assessment.attempt.student_id", "student.student.student_id"],
];

/** Foreign keys plus the declared links, as {from: {s, t, columns}, to: {s, t, columns}}. */
export async function links(tables) {
  const keys = await read(`select a.nspname fs, ac.relname ft, b.nspname ts, bc.relname tt,
      (select array_agg(attname::text order by k.i) from unnest(c.conkey) with ordinality k(num, i) join pg_attribute on attrelid=c.conrelid and attnum=k.num) fc,
      (select array_agg(attname::text order by k.i) from unnest(c.confkey) with ordinality k(num, i) join pg_attribute on attrelid=c.confrelid and attnum=k.num) tc
    from pg_constraint c join pg_class ac on ac.oid=c.conrelid join pg_namespace a on a.oid=ac.relnamespace
    join pg_class bc on bc.oid=c.confrelid join pg_namespace b on b.oid=bc.relnamespace where c.contype='f' order by 1,2,5`);
  const all = keys.map((k) => ({ from: { s: k.fs, t: k.ft, columns: k.fc }, to: { s: k.ts, t: k.tt, columns: k.tc } }));
  const exists = (x) => tables.some((y) => y.s === x.s && y.t === x.t);
  const id = (l) => [l.from.s, l.from.t, l.from.columns, l.to.s, l.to.t].join("|");
  for (const pair of DECLARED) {
    const [from, to] = pair.map((text) => { const [s, t, column] = text.split("."); return { s, t, columns: [column] }; });
    if (exists(from) && exists(to) && !all.some((l) => id(l) === id({ from, to }))) all.push({ from, to, declared: true });
  }
  return all;
}

// Most tables hold references the database has no foreign key for. A column named after another table's key
// (course_code -> course.code, skill_id -> skill.id) counts as a link only if its values are really there.
const GENERIC = ["id", "code", "name", "seq", "version"];
const MATCH_SHARE = 0.9;
let matches = { at: 0, found: [] };

export async function matchedLinks() {
  if (Date.now() - matches.at < 300000) return matches.found;
  const columns = await read(`select n.nspname s, c.relname t, a.attname name,
      coalesce(i.indnatts = 1 and a.attnum = i.indkey[0], false) key
    from pg_class c join pg_namespace n on n.oid=c.relnamespace
    join pg_attribute a on a.attrelid=c.oid and a.attnum>0 and not a.attisdropped
    left join pg_index i on i.indrelid=c.oid and i.indisprimary
    where c.relkind in ('r','p') and n.nspname !~ '^pg_' and n.nspname <> 'information_schema' and c.relname !~ '_history$'
      and format_type(a.atttypid, a.atttypmod) ~ '^(text|character|integer|bigint|uuid)' order by 1,2,3`);
  const keys = columns.filter((c) => c.key);
  const found = [];
  for (const column of columns) {
    const candidates = [];
    for (const key of keys) {
      if (key.s === column.s && key.t === column.t) continue;
      const exact = column.name === `${key.t}_${key.name}` || (column.name === key.name && !GENERIC.includes(key.name));
      if (exact || column.name === `${key.t.split("_").pop()}_${key.name}`) candidates.push({ key, exact });
    }
    const scored = [];
    for (const { key, exact } of candidates) {
      // A slow or impossible comparison only means no line is drawn.
      const [row] = await read(`select count(*)::int total, count(k.v)::int hit
        from (select distinct ${ident(column.name)}::text v from ${qualified(column)} where ${ident(column.name)} is not null limit 500) c
        left join (select distinct ${ident(key.name)}::text v from ${qualified(key)}) k on k.v = c.v`).catch(() => []);
      if (row?.total && row.hit / row.total >= MATCH_SHARE) scored.push({ key, exact, share: row.hit / row.total });
    }
    // The table named exactly wins, then one in the same schema, then the closest match.
    scored.sort((a, b) => b.exact - a.exact || (b.key.s === column.s) - (a.key.s === column.s) || b.share - a.share || a.key.t.length - b.key.t.length);
    if (scored.length) found.push({ from: { s: column.s, t: column.t, columns: [column.name] }, to: { s: scored[0].key.s, t: scored[0].key.t, columns: [scored[0].key.name] }, declared: true });
  }
  matches = { at: Date.now(), found };
  return found;
}
