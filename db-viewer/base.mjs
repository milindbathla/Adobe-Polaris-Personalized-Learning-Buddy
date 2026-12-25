// The base state: a frozen copy of the working database plus its calendar files, and the way back to it.
// Run: node --env-file=<.env> base.mjs save | status
// This swaps whole databases; it never changes a table or schema.
// Databases are copied file by file: the default method took minutes for this one, file copy about half a minute.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import pg from "pg";
import connectionString from "pg-connection-string";
import { assertLocal, ident } from "./db.mjs";

const defaults = () => ({ url: process.env.DATABASE_URL, calendar: process.env.CALENDAR_STUDENTS_DIR });

function names({ url, calendar }) {
  assertLocal(url);
  const parsed = connectionString.parse(url);
  const target = parsed.database;
  if (!target || target === "postgres" || /_(base|before_reset|base_new)$/.test(target)) throw new Error(`Refusing to use "${target}" as the working database`);
  return {
    target, base: `${target}_base`, fresh: `${target}_base_new`, undo: `${target}_before_reset`,
    calendar: calendar ? path.resolve(calendar) : null,
    // Database commands cannot run while connected to the database they act on.
    admin: { host: parsed.host, port: parsed.port || undefined, user: parsed.user, password: parsed.password || undefined, database: "postgres" },
  };
}

async function withAdmin(n, work) {
  const client = new pg.Client(n.admin);
  await client.connect();
  try {
    return await work(client);
  } finally {
    await client.end();
  }
}

const exists = async (client, name) => (await client.query("select 1 from pg_database where datname=$1", [name])).rowCount > 0;
const drop = (client, name) => client.query(`drop database if exists ${ident(name)} with (force)`);

async function requireFree(client, name) {
  // A closed connection can linger on the server for a moment.
  let rows;
  for (let attempt = 0; attempt < 10; attempt++) {
    rows = (await client.query("select pid, coalesce(nullif(application_name,''),'unnamed program') who from pg_stat_activity where datname=$1", [name])).rows;
    if (!rows.length) return;
    await new Promise((done) => setTimeout(done, 100));
  }
  throw new Error(`Stop these first, they are connected to ${name}: ${rows.map((r) => `${r.who} (process ${r.pid})`).join(", ")}`);
}

function replaceFolder(from, to) {
  fs.rmSync(to, { recursive: true, force: true });
  if (fs.existsSync(from)) fs.cpSync(from, to, { recursive: true });
}

/** {name, saved, calendar} for the saved base, or null when none is saved. */
export async function baseInfo(options = defaults()) {
  const n = names(options);
  return withAdmin(n, async (client) => {
    const [row] = (await client.query("select shobj_description(oid,'pg_database') note from pg_database where datname=$1", [n.base])).rows;
    return row ? { name: n.base, target: n.target, saved: row.note, calendar: Boolean(n.calendar) && fs.existsSync(`${n.calendar}.base`) } : null;
  });
}

export async function saveBase(options = defaults()) {
  const n = names(options);
  await withAdmin(n, async (client) => {
    await requireFree(client, n.target);
    // Build the new base completely before the old one is removed.
    await drop(client, n.fresh);
    await client.query(`create database ${ident(n.fresh)} template ${ident(n.target)} strategy file_copy`);
    if (n.calendar) {
      if (!fs.existsSync(n.calendar)) throw new Error(`Calendar folder not found: ${n.calendar}`);
      replaceFolder(n.calendar, `${n.calendar}.base`);
    }
    await drop(client, n.base);
    await client.query(`alter database ${ident(n.fresh)} rename to ${ident(n.base)}`);
    await client.query(`alter database ${ident(n.base)} allow_connections false`);
    await client.query(`comment on database ${ident(n.base)} is '${new Date().toISOString()}'`);
  });
}

export async function resetToBase(options = defaults()) {
  const n = names(options);
  await withAdmin(n, async (client) => {
    if (!(await exists(client, n.base))) throw new Error(`No base is saved. Save one with: node base.mjs save`);
    if (n.calendar && !fs.existsSync(`${n.calendar}.base`)) throw new Error(`No base calendar at ${n.calendar}.base. Save the base again.`);
    await requireFree(client, n.target);
    await drop(client, n.undo);
    await client.query(`alter database ${ident(n.target)} rename to ${ident(n.undo)}`);
    try {
      await client.query(`create database ${ident(n.target)} template ${ident(n.base)} strategy file_copy`);
      if (n.calendar) {
        replaceFolder(n.calendar, `${n.calendar}.before_reset`);
        replaceFolder(`${n.calendar}.base`, n.calendar);
      }
    } catch (error) {
      await drop(client, n.target);
      await client.query(`alter database ${ident(n.undo)} rename to ${ident(n.target)}`);
      throw error;
    }
  });
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const command = process.argv[2];
  try {
    if (command === "save") await saveBase();
    else if (command !== "status") throw new Error("Usage: node base.mjs save | status");
    const info = await baseInfo();
    console.log(info ? `Base ${info.name}, saved ${info.saved}${info.calendar ? ", with calendar files" : ", database only"}` : "No base is saved.");
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
