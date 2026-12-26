# Polaris

Polaris helps university students choose goals, build a study plan and practise with quizzes and learning materials. The Inter IIT Adobe submission is on `main`.

## Project Demonstration

[![Polaris — Project Demo](https://img.youtube.com/vi/3sCGvDhBUtc/maxresdefault.jpg)](https://youtu.be/3sCGvDhBUtc)

*Click the thumbnail to watch the complete project demonstration.*

## Run on Windows

Use Python 3.12 and Node.js 24. From the project root in PowerShell, install once on a new checkout. Reuse a working virtual environment and skip installation when dependencies are already present.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix web ci
npm.cmd --prefix web run build
```

Start the configured local application in its own terminal.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-Polaris.ps1
```

Open [Polaris](http://localhost:3000). Keep the terminal open. Ctrl+C stops the four application services. To stop them from another PowerShell window, run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-Polaris.ps1 -Stop`. The database stays running. Rebuild after web changes. If a port is occupied, check `netstat -ano` and stop the prior Polaris launcher before retrying.

The launcher expects a provisioned `polaris_local` database on 127.0.0.1 port 55439. It reads DATABASE_URL or the Windows user-encrypted connection string in `%LOCALAPPDATA%\Polaris\local.sec`. It checks curriculum availability and never creates or resets databases. Logs are in that same local application directory. The current development server uses a temporary PostgreSQL cluster. After a reboot, if that cluster is stopped and the directory still exists, start only that cluster with the matching PostgreSQL installation.

```powershell
$cluster = Join-Path $env:TEMP 'Polaris-phase2-034574c'
& 'C:\Program Files\PostgreSQL\19\bin\pg_ctl.exe' -D "$cluster\pgdata" -l "$cluster\pg.log" -o "-h 127.0.0.1 -p 55439" start
```

Use synthetic accounts only. Local demo login uses the prototype verification code defined in `web/src/server/accounts/rules.ts` and sends no mail. Sessions expire on restart. Local accounts live in ignored `web/.data` and must match the selected database. The bundled reference subset covers Chemical Engineering. Mathematics requires a separate curriculum. A first-semester student can start without a transcript. Later semesters require past courses. Select a goal before requesting a roadmap. The launcher uses placeholder chat models and disables the scheduler. Keep provider credentials unset for offline use.

## Architecture

Next.js handles account sessions and calls three authenticated loopback services. The orchestrator manages onboarding, student-scoped memory and planning. The chat agent loads skills and delegates specialist work through the gateway. Validate actions and confirm mutations before writing. PostgreSQL holds reference data, student records and durable memory. Personal calendar events remain in JSON. Preserve student isolation in retrieval and caches, use bounded read-only SQL and retain lexical fallback when embeddings are unavailable. Assessment evidence takes precedence over estimated mastery. Plans should honor prerequisites, learner edits and time limits.

## Explore without a database

Use Node.js 24 and npm. From the repository root, install the locked frontend dependencies and check the production build.

```sh
cd web
npm ci
npx tsc --noEmit
node --experimental-strip-types src/features/timeline/timeline-math.check.ts
npm run build
```

Run `npm start` in that directory to inspect the login screen. Authenticated pages require the services and data below. See the [web guide](web/README.md) for routing and styles.

## Manual provisioning for a separate environment

1. Use Python 3.12 in a virtual environment. Run `python -m pip install -r requirements.txt` from the root with the environment active. The external PostgreSQL path uses `DATABASE_URL`. Windows may lack a wheel for the optional local test server `pgserver` included in that file.
2. Provide a dedicated development PostgreSQL database with `pg_trgm` (Compose targets version 16). Vector memory also requires pgvector. Use an authorized, anonymized dataset or synthetic equivalent. The migrations create schema. The engines also need a programme and courses, reference rules, offerings and an academic calendar. Student journeys need matching profiles, goals, enrolments and calendar state. The private submission dump, workbooks, student seed adapter and sample trees are external.
3. Set a unique URL-safe POSTGRES_PASSWORD and update LOCAL_DATABASE_URL for Compose. Copy `.env.example` to a local `.env`. Set `DATABASE_URL`, `ORCH_STORE=pg`, `AGENT_API_KEY` and `ORCH_API_KEY`. For offline checks leave provider keys unset, use placeholder chat models and disable scheduled work with `ORCH_RUN_SCHEDULER=0`. Keep all local secrets out of Git.
4. Configure `web/.env.local`. Use `BUDDY_GATEWAY_KEY` and `BUDDY_ORCH_KEY` matching the two service keys, a separate random `BUDDY_SESSION_SECRET`, and `BUDDY_AGENT_KEY` if the chat service has its own key. The server adapter defaults to the loopback ports below. Overrides are `BUDDY_GATEWAY_URL`, `BUDDY_ORCH_URL`, `BUDDY_AGENT_URL` and `BUDDY_VOICE_URL`.
5. Once the target is verified as a disposable development database, inspect `python -m backend.app.db.migrate --status`. Apply pending migrations with `python -m backend.app.db.migrate` and provision the approved data. Never run reset or sync against the original database. Compose defines the same services in `docker-compose.yml`. A fresh volume still needs data before the engines can start.

## Manual service commands

Use separate terminals after provisioning. Start the gateway and orchestrator before chat, then start the web application. Each Python HTTP service exposes `/api/health` and `/docs`.

| Component | Local command from the project root | Port |
| --- | --- | --- |
| [Agent gateway](agent_gateway/README.md) | `python -m agent_gateway --port 8100` | 8100 |
| [Orchestrator](orchestrator/README.md) | `python -m orchestrator serve --port 8200` | 8200 |
| [Chat agent](chat_agent/README.md) | `python -m chat_agent --port 8250` | 8250 |
| [Website](web/README.md) | `npm --prefix web run dev` | 3000 |
| [Optional viewer](db-viewer/README.md) | From `db-viewer/`, run `npm ci`, then `node --env-file=../.env server.mjs` | 4000 |

Use synthetic data only. The published account seed is empty. Register a synthetic account locally. Model-backed chat, quizzes, embeddings and OCR may transmit data or incur charges when configured. Optional [voice](voice_service/README.md) needs separate local models.

## Component guides

- [Onboarding](onboarding/DESIGN.md), [personalization](orchestrator/personalization/README.md) and [calendar storage](<calander object/calander_object.md>)
- [Recommendation and scheduling](recommendation_system/README.md), [assessment](assessment_agent/README.md), [evaluation criteria](assessment_agent/evaluation_metrics.md) and [flashcards](flashcards/README.md)

## Validation

Run `python -m unittest discover -s db-viewer/buddy-link -p "test_*.py"` for the standalone viewer hook checks. Full pytest collection requires external input manifests, the flashcards UI package and sample calendars. Use a dedicated throwaway server for `TEST_DATABASE_URL`. The suite creates and drops test databases. `make test` covers a subset. Use `python -m pytest` for full discovery and run the viewer suites separately.
