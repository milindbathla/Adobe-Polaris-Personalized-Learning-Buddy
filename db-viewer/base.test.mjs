// Reset and base, on throwaway databases created and dropped here. The working database is never touched.
// Run: node --env-file=<.env with DATABASE_URL> --test base.test.mjs
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import pg from "pg";
import connectionString from "pg-connection-string";
import { baseInfo, resetToBase, saveBase } from "./base.mjs";

const NAME = `viewer_test_${process.pid}`;
const PORT = 4179;
const parsed = connectionString.parse(process.env.DATABASE_URL);
const config = (database) => ({ host: parsed.host, port: parsed.port || undefined, user: parsed.user, password: parsed.password || undefined, database });
const url = `postgresql://${parsed.user}${parsed.password ? `:${encodeURIComponent(parsed.password)}` : ""}@${
  parsed.host.startsWith("/") ? `/${NAME}?host=${encodeURIComponent(parsed.host)}` : `${parsed.host}:${parsed.port || 5432}/${NAME}`}`;
const folder = fs.mkdtempSync(path.join(os.tmpdir(), "viewer-test-"));
const calendar = path.join(folder, "calendar");
const options = { url, calendar };

async function sql(database, text) {
  const client = new pg.Client(config(database));
  await client.connect();
  try {
    return (await client.query(text)).rows;
  } finally {
    await client.end();
  }
}
const values = async (database = NAME) => (await sql(database, "select x from t order by x")).map((r) => r.x);
const note = (text) => fs.writeFileSync(path.join(calendar, "note.txt"), text);
const drop = async () => {
  for (const name of [NAME, `${NAME}_base`, `${NAME}_before_reset`]) await sql("postgres", `drop database if exists "${name}" with (force)`);
};

before(async () => {
  await drop();
  await sql("postgres", `create database "${NAME}"`);
  await sql(NAME, "create table t (x int primary key); insert into t values (1)");
  fs.mkdirSync(calendar);
  note("base");
});
after(async () => {
  await drop();
  fs.rmSync(folder, { recursive: true, force: true });
});

test("reset is refused until a base is saved", async () => {
  assert.equal(await baseInfo(options), null);
  await assert.rejects(resetToBase(options), /No base/);
  assert.deepEqual(await values(), [1]);
});

test("a remote database is refused", async () => {
  const remote = { url: "postgresql://u:p@example.com/buddy", calendar };
  await assert.rejects(saveBase(remote), /Refusing/);
  await assert.rejects(resetToBase(remote), /Refusing/);
});

test("reset returns data and calendar to the base and keeps one undo copy", async () => {
  await saveBase(options);
  assert.ok((await baseInfo(options)).saved);
  await assert.rejects(sql(`${NAME}_base`, "select 1"), /not currently accepting connections/);
  await sql(NAME, "insert into t values (2)");
  note("edited");
  fs.writeFileSync(path.join(calendar, "extra.txt"), "new");
  await resetToBase(options);
  assert.deepEqual(await values(), [1]);
  assert.equal(fs.readFileSync(path.join(calendar, "note.txt"), "utf8"), "base");
  assert.ok(!fs.existsSync(path.join(calendar, "extra.txt")));
  assert.deepEqual(await values(`${NAME}_before_reset`), [1, 2]);
  assert.equal(fs.readFileSync(path.join(`${calendar}.before_reset`, "note.txt"), "utf8"), "edited");
  await sql(NAME, "insert into t values (3)");
  await resetToBase(options);
  assert.deepEqual(await values(), [1]);
});

test("reset and save are refused while another program is connected", async () => {
  await sql(NAME, "insert into t values (4)");
  const other = new pg.Client({ ...config(NAME), application_name: "other-program" });
  await other.connect();
  try {
    await assert.rejects(resetToBase(options), /other-program/);
    await assert.rejects(saveBase(options), /other-program/);
  } finally {
    await other.end();
  }
  assert.deepEqual(await values(), [1, 4]);
});

test("the page resets only on a confirmed POST from itself", async () => {
  const server = spawn("node", [fileURLToPath(new URL("server.mjs", import.meta.url))],
    { env: { ...process.env, DATABASE_URL: url, CALENDAR_STUDENTS_DIR: calendar, PORT: String(PORT), CHANGES_FILE: path.join(folder, "changes.jsonl") }, stdio: ["ignore", "pipe", "inherit"] });
  const here = `http://127.0.0.1:${PORT}`;
  const post = (confirm, origin = here) => fetch(`${here}/reset`, { method: "POST", redirect: "manual",
    headers: { "content-type": "application/x-www-form-urlencoded", ...(origin ? { origin } : {}) }, body: new URLSearchParams({ confirm }) });
  try {
    await new Promise((ok, fail) => { server.stdout.once("data", ok); server.once("exit", (code) => fail(new Error(`viewer exited ${code}`))); });
    assert.match(await (await fetch(`${here}/?page=reset`)).text(), new RegExp(`name="confirm"[\\s\\S]*|${NAME}`));
    await fetch(`${here}/reset?confirm=${NAME}`);
    assert.deepEqual(await values(), [1, 4], "a GET must not reset");
    assert.equal((await post(NAME, "http://evil.example")).status, 403);
    assert.equal((await post(NAME, "")).status, 403);
    assert.match(await (await post("wrong")).text(), /does not match/);
    assert.deepEqual(await values(), [1, 4]);
    await fetch(`${here}/?s=public&t=t`); // leaves the viewer's own pooled connections open
    fs.writeFileSync(path.join(folder, "changes.jsonl"), "{}\n");
    assert.match(await (await post(NAME)).text(), /Reset done/);
    assert.ok(!fs.existsSync(path.join(folder, "changes.jsonl")), "the record of edits goes with the data");
    assert.deepEqual(await values(), [1]);
    assert.match(await (await fetch(`${here}/?s=public&t=t`)).text(), /1 rows/);
  } finally {
    server.kill();
  }
});
