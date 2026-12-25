# Polaris web app

Study planner for university students. Next.js 16, React 19, TypeScript, Tailwind 4. Data comes from the Python services in this repository through the adapter in `src/server/backend/`. See the [setup instructions](../README.md) for the submission on `main`.

## Run

Follow the [installation and build steps](../README.md#explore-without-a-database). For development, run `npm run dev` from `web/` and open http://localhost:3000. Run `npm run lint` separately from the production build.

The demo sign-in code and the seeded `@demo.edu` students work in `npm run dev`. A production build (`npm start`)
refuses code sign-in and sign-up unless it is started with `DEMO_LOGIN=1`.

## Screens
Onboarding: `/signup` → `/onboarding` (welcome) → `/onboarding/{aim,academics,about}` → `/onboarding/goal` (goal map at `/onboarding/goal/map`) → `/dashboard`. Academic details starts a session on the backend's onboarding service and reads the grade sheet; "getting to know you" is a chat that asks the service's own questions; the plan is built when the goal is accepted. App pages need a student, so the path cannot be skipped. Accounts are demo accounts kept in `.data/accounts.json`; test logins are in `test-accounts.json`. A scanned grade sheet needs `ONBOARDING_OCR=mistral` in the backend's `.env`.

`/login`, `/signup`, `/onboarding`, `/dashboard`, `/roadmap`, `/timeline`, `/workbook?tab=notes|assignments|quizzes|exams`, `/progress?tab=gaps`, `/course/MTH102`, `/quiz/mth102-q19`.

Controls without a destination call `notReady()` from `src/components/ui/toast.tsx`.

## Layout
```
src/
  app/          routes; (auth) and (app) groups; app/api = adapter to the backend
  components/   ui/ (button, drawer, tabs ...) and shell/ (sidebar, header)
  features/     one folder per screen
  server/       backend adapter and demo accounts
  lib/          constants (name, demo date, routes), API client
  types/        shared types
```

## Things to know
- **Product name:** `APP_NAME` in `src/lib/constants.ts`.
- **Backend:** screens call same-origin routes under `/api`; `src/server/backend/` calls the services with server-only keys. Settings: the `BUDDY_*` names in `.env.local` (see the top-level README). Never prefix them with `NEXT_PUBLIC_`.
- **Demo auth only:** accounts are in `.data/accounts.json`, seeded from `test-accounts.json`; the one-time code is fixed. `src/proxy.ts` guards the pages.
- **Styles:** CSS Modules do not work here (`next.config.ts` sends every CSS file through Tailwind); use Tailwind classes or prefixed plain stylesheets.
