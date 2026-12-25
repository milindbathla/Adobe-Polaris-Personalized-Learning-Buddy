# Database viewer

Browser view of the project database: tables, rows with history and linked records, a page per student,
a map of all tables and their links,
coverage against the problem statement's data targets, editing, and reset to a saved base. It replaces Adminer.

    docker compose up db db-viewer          # http://localhost:4000
    node --env-file=<.env> server.mjs       # without Docker, after `npm ci`
    node --env-file=<.env> --test viewer.test.mjs
    node --env-file=<.env> --test ui.test.mjs      # the app-like pages

`DATABASE_URL` must be a local socket, `localhost` or the Compose host `db`; anything else is refused.
It never changes a table or schema. It changes data only through the edit forms and the Reset page.

## Base and reset

    node --env-file=<.env> base.mjs save     # freeze the current database and calendar files as the base
    node --env-file=<.env> base.mjs status

The Reset page replaces the database with a copy of the base (file copy, about half a minute for 375 MB on a USB
drive) and keeps the replaced one as `<name>_before_reset`. Stop the app's services first, start them after.
`CALENDAR_STUDENTS_DIR` is saved and restored with it. The website's `web/.data/accounts.json` is not.

## Editing

Student data goes through the app's gateway (`GATEWAY_URL`, default `http://127.0.0.1:8100`; `AGENT_API_KEY`).
A student's year and current term, and a course's title and credits, are written directly (`origin = 'admin'`) and affected students are planned again. A new course (Add a course page) goes through the app's gateway tools `kb.*_course` (D98): catalogue, offering, prerequisites, planner course, topics and skills in one transaction, the indexes rebuilt in the background.

Tests: `base.test.mjs` and `edit.test.mjs` create and drop `viewer_test_*` databases. `edit.test.mjs` needs a saved base.

The Compose database starts empty: no Compose service creates or loads it. Until one does, load a dump of a local
database into the `db` service (`pg_dump --no-owner --no-privileges`, then `docker compose exec -T db psql -U buddy buddy`).

## Re-processing after an edit

Every saved edit is announced as one change (`reprocess.mjs`) and listed on the Changes page. Set `REPROCESS_URL`
(local only, with `REPROCESS_KEY`) and the buddy receives it as `POST` and answers
`{ "status": "done" | "plan_rejected" | "restart_needed" | "pending" | "failed", "detail", "students" }`.
For the local buddy use `REPROCESS_URL=http://127.0.0.1:8100/api/viewer/changes` (needs the gateway and orchestrator started
through `backend/out/serve.py`, which loads `buddy-link/viewer_hook.py`). Without it a built-in handler uses the gateway; course changes then wait for a restart and "Send again".
See the [change protocol](#change-protocol) and [optional buddy hook](buddy-link/README.md).

## Metrics

`?page=metrics` shows the product success and evaluation measures from the team's metrics sheet. Read only. Choose a period (last 7, 28 or 84 days, this semester, all time). Every number shows its sample and says N/A when nothing was eligible. Recommended tasks count only from the moment a student has a plan, so loaded history is not counted as use. Set `CALENDAR_STUDENTS_DIR` to include study blocks marked done.

Most numbers come from the existing tables. The web app also records a few events itself in `student.metric_event` (migration 0032, an append-only log written through the workbook service): the Ask Buddy entry point shown and opened (once per browser session), the 1 to 5 usefulness rating and the one-time 0 to 10 NPS question on the quiz result, each tested skill's mastery before and after a quiz, and the result of the two-step explain-and-correct check (Settings, Support). A measure with nothing recorded yet says "Not collected yet". Assumed: a skill counts as mastered at 70 (`MASTERY_THRESHOLD` in `pages/metrics.mjs`).

## Look

The pages copy the web app's look (`theme.mjs`; no code is shared with `web/`). A change is made from the student's page or the
Courses page, checked as Now and After, and ends on a page saying what changed.

## Operational boundaries

Use the viewer on a local development copy. Browsing follows primary keys and known relationships. The map also infers links from matching values, so an empty dataset hides useful edges. Preserve historical versions when comparing edits. Reset requires a saved base and exclusive access. It replaces working data and is separate from applying migrations. A fresh Compose volume has no populated base.

For regression checks, use a disposable database with a matching base, a synthetic student, current course records and a valid course-to-skill mapping. Run all five suites from this directory with `node --test base.test.mjs edit.test.mjs metrics.test.mjs ui.test.mjs viewer.test.mjs` and an isolated DATABASE_URL. The package test script selects the viewer suite alone. Check the host-header response and server teardown if Node reports a late socket reset.

## Change protocol

Every save calls one function, `announce(change)`. Nothing else in the viewer knows who is listening.

**Change** (event names are the app's; the shape is the viewer's own, not the app's `ChangeEvent`):

```json
{ "event_id": "evt_...", "event_type": "profile.changed", "student_id": "S5002",
  "source": "db-viewer", "occurred_at": "2026-12-01T23:50:00+05:30",
  "payload": { "table": "student.student", "key": {"student_id": "S5002"},
               "changed": {"current_year": [2, 3]}, "affected_students": ["S5002"], "already_replanned": false, "replanned": null } }
```

`already_replanned` is true when an app function saved the edit and planned at the same time: the receiver then only
needs to refresh what it holds. `replanned` then holds what the app answered (`{status, detail, plan_version}`), otherwise `null`.

| Edit | `event_type` | `student_id` |
|---|---|---|
| Grades, courses passed or failed, CPI, year, term | `profile.changed` | the student |
| Evidence | `evidence.recorded` | the student |
| Goal | `goal.changed` | the student |
| Study hours | `preferences.changed` | the student |
| Course added or changed | `kb.rebuilt`  | none, `affected_students` lists them |

**Delivery:** if `REPROCESS_URL` is set, `POST` the change there (local addresses only, `x-api-key` from
`REPROCESS_KEY`, else `AGENT_API_KEY`). If it is not set, a built-in handler does what is possible today: the gateway replan for student
changes, and "waiting for a restart" for `kb.rebuilt`.

**Reply:** `{ "status": "done" | "plan_rejected" | "restart_needed" | "failed", "detail": "...",
"students": [{"student_id", "status", "plan_version", "detail"}] }`

**Rules:** the receiver must treat a repeated `event_id` as already handled (the built-in handler differs because sending
again plans again). The edit is saved first and is never undone because delivery failed.
The viewer waits up to 120 s, then marks the change `pending`.
