# Buddy link: how a viewer edit reaches the buddy

The PS asks that "any edit must trigger re-processing so the buddy reflects it immediately". This folder is the
buddy's half of that. The viewer's half is `../reprocess.mjs`. The message format between them is in
`../README.md#change-protocol`.

## What it does

When someone saves an edit in the db viewer (a student's CPI, goal, study hours, evidence, a course title and so on):

1. The viewer saves the edit in the database (through the gateway's own functions where one exists).
2. The viewer sends one **change** to the buddy: `POST /api/viewer/changes` on the gateway (port 8100).
3. The gateway **plans the student again** and hands the change on to the orchestrator (port 8200), which refreshes
   what it holds and tells its chat side that something changed.
4. The answer goes back to the viewer, which lists it on the **Changes** page: `done`, `plan_rejected` (the planner
   kept the old plan, with the reason), `failed`, or `pending` (the buddy did not answer; **Send again** repeats it).

```
viewer :4000 --POST /api/viewer/changes--> gateway :8100 --POST ...?refresh_only=1--> orchestrator :8200
   saves the edit                            replans the student                       refreshes its copy,
   shows the result  <-----reply-----------  (or reloads the catalogue)  <---reply---  tells the chat side
```

## What happens for each kind of edit

| Edit | Buddy does |
|---|---|
| Student data (profile, goal, study hours, evidence) | Forgets the planner's stored stages for that student, tells the chat service, plans the student again. If the app function that saved the edit already planned, it does not plan twice. |
| Course added or changed (`kb.rebuilt`) | Reloads the course catalogue in both services **without a restart**, then plans each affected student again. If the catalogue does not load, the old one stays and the reply is `failed`. |

A plan the planner rejects is never saved; the student keeps the old plan and the Changes page shows why.

## How it is plugged in

The repository's service code is **not modified**. `viewer_hook.py` is loaded before a service starts and adds the
endpoint to it:

- `backend/out/serve.py` (a local start script, not in the repo) calls `viewer_hook.install("<module>")` and then runs
  the gateway or orchestrator as usual. Anyone can write the same few lines in their own start script:

  ```python
  sys.path.insert(0, ".../db-viewer/buddy-link")
  import runpy, viewer_hook
  viewer_hook.install(module)                  # "agent_gateway" or "orchestrator"
  sys.argv = [module, "--port", port]
  runpy.run_module(module, run_name="__main__", alter_sys=True)
  ```
- Starting a service without it simply has no `/api/viewer/changes`; the viewer then shows the change as `pending`
  (or uses its built-in fallback if `REPROCESS_URL` is not set).

## Setup

1. Start the gateway and the orchestrator through the start script above.
2. Start the viewer with `REPROCESS_URL=http://127.0.0.1:8100/api/viewer/changes`. It sends `AGENT_API_KEY` as the
   key unless `REPROCESS_KEY` is set. The gateway uses `ORCH_API_KEY` (and `ORCH_URL`, default
   `http://127.0.0.1:8200`) to reach the orchestrator.
3. Edit something in the viewer and open **Changes**.

## Safety rules

- Local only: the viewer refuses any `REPROCESS_URL` that is not `localhost`, `127.0.0.1` or `[::1]`.
- The endpoint needs the service key; a per-student key is refused (403).
- The viewer saves the edit first. A failed delivery never undoes it.
- No tables, schemas, triggers or roles are created or changed by any of this.

## Limits

- Only edits made **through the viewer** are noticed. An edit made directly in psql or another tool is not.
- "Send again" on a student change plans the student again.
- Times on the Changes page are UTC.

## Files and tests

| File | Purpose |
|---|---|
| `viewer_hook.py` | The endpoint, the replanning and the catalogue reload. |
| `test_viewer_hook.py` | 10 tests with stand-in services (no database or network needed). |

```bash
backend/.venv/bin/python -I -m unittest discover -s db-viewer/buddy-link -p 'test_*.py'
```

The viewer's side is tested in `../edit.test.mjs` (`node --env-file=backend/.env --test edit.test.mjs`).
