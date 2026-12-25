/**
 * The orchestrator's onboarding service, on behalf of the signed-in account (onboarding/api.py: one question at a
 * time). The session id and, after commit, the student id come from the cookie and account store, never the browser.
 */
import { BackendError, gateway, orchestrator } from "@/server/backend/client";
import { getSession, setSession, type Session } from "@/server/backend/session";
import { average, matchesCpi, semesterCounts } from "@/features/onboarding/academics/grades";
import { SUPPORTED_PROGRAMMES } from "@/features/onboarding/academics/programmes";
import type { GradesheetRead, OnboardingView } from "@/types/onboarding";
import { findAccount, saveAccount } from "./store";

/** Reading a scanned gradesheet and building the first plan take longer than an ordinary call. */
const SLOW = { timeoutMs: 180_000 };
const OTHER = "__other__";
const BASE = "/api/onboarding/sessions";

export async function requireAccount(): Promise<Session & { email: string }> {
  const s = await getSession();
  if (!s?.email) throw new BackendError(401, "UNAUTHENTICATED", "Log in to continue.");
  // The account can be bound while the cookie is not: the reply that set it was lost (a reload during the ~40 s the
  // plan takes to build). Bind the cookie now, so the screen goes on to the dashboard instead of re-sending answers.
  const bound = s.studentId ?? findAccount(s.email)?.studentId;
  // a student who opened "Explore goal paths" has a session again until it is committed
  if (bound && !findAccount(s.email)?.onboardingSessionId) {
    if (!s.studentId) await setSession({ email: s.email, studentId: bound });
    throw new BackendError(409, "ALREADY_ONBOARDED", "Onboarding is already complete.");
  }
  return { ...s, email: s.email };
}

async function requireSession() {
  const s = await requireAccount();
  const id = s.onboardingSessionId ?? findAccount(s.email)?.onboardingSessionId;
  if (!id) throw new BackendError(409, "NOT_STARTED", "Add your academic details first.");
  return { email: s.email, id: encodeURIComponent(id) };
}

/** `pendingCpi` value for a first-semester student: there is no CPI yet, so the chat must not ask for one. */
const NO_CPI_YET = "none";
const SKIP = "__skip__";
const NONE = "__none__";

type Reply = { question_id: string; selected: string[]; value?: string; other_text?: string };

/**
 * The answer the chat gives on the student's behalf, or null to ask them:
 * - cpi: the academic details screen already took it (or the student is in the first semester and has none);
 * - gradesheet_confirm: the academic details screen showed what was read and the student checked it there. The CPI
 *   and course rows they changed go with the confirmation, so their values are the ones kept;
 * - resume_upload: not asked: there is nothing to attach it with;
 * - manual_courses: not asked: the academic details screen took every past course (sent here as typed), or a grade
 *   sheet was read; for a first-semester student there is nothing to list;
 * - goal_secondary: the goal is chosen once, on the goal map (a second "anything else?" list read as asking again);
 * - goal_choice: a goal already settled in the chat (typed and confirmed, or picked as the role) is not re-offered;
 * - skills_known and diagnostic_offer: not asked; the goal's topic ratings screen (/goals/rate) replaces them.
 */
async function autoReply(email: string, id: string, view: OnboardingView): Promise<Reply | null> {
  const q = view.question;
  if (!q) return null;
  if (q.id === "gradesheet_confirm") {
    const account = findAccount(email);
    const typed = account?.pendingCpi;
    const read = (q.context.extraction as { cpi?: number | null } | undefined)?.cpi;
    const lines = [...(account?.pendingFix ?? [])];
    if (typed && typed !== NO_CPI_YET && Number(typed) !== read) lines.unshift(`CPI: ${Number(typed).toFixed(2)}`);
    // the corrections go with the "confirm" itself: the service keeps only the latest answer to a question, so a
    // separate "fix" followed by "confirm" loses them
    return { question_id: q.id, selected: ["confirm"], ...(lines.length ? { other_text: lines.join("\n") } : {}) };
  }
  if (q.id === "cpi") {
    const cpi = findAccount(email)?.pendingCpi;
    if (!cpi) return null;
    saveAccount(email, { pendingCpi: undefined });
    return cpi === NO_CPI_YET ? { question_id: q.id, selected: [SKIP] } : { question_id: q.id, selected: [], value: cpi };
  }
  // The chat has no way to attach a file, so the resume is not offered.
  if (q.id === "resume_upload") return { question_id: q.id, selected: [SKIP] };
  if (q.id === "manual_courses") {
    const typed = findAccount(email)?.pendingCourses;
    if (!typed?.length) return { question_id: q.id, selected: [SKIP] };
    saveAccount(email, { pendingCourses: undefined });
    return { question_id: q.id, selected: [], value: typed.join("\n") };
  }
  if (q.id === "goal_secondary") return { question_id: q.id, selected: [NONE] };
  if (q.id === "goal_choice") {
    const r = await orchestrator<{ goal?: { catalogue_id?: string | null } }>("GET", `${BASE}/${id}/report`);
    const accepted = r.goal?.catalogue_id;
    const hit = accepted ? q.options.find((o) => o.detail?.goal_id === accepted) : undefined;
    return hit ? { question_id: q.id, selected: [hit.value] } : null;
  }
  if (q.id === "skills_known") return { question_id: q.id, selected: [NONE] };
  if (q.id === "diagnostic_offer") return { question_id: q.id, selected: ["no"] };
  return null;
}

/** Answers what the chat already knows, then returns the first question the student has to answer. */
async function fillKnown(email: string, id: string, view: OnboardingView) {
  let notice = view.notice;
  for (let i = 0; i < 8; i++) {
    const reply = await autoReply(email, id, view);
    if (!reply) break;
    view = await orchestrator<OnboardingView>("POST", `${BASE}/${id}/answers`, reply, SLOW);
    notice = view.notice ?? notice;
  }
  return { ...view, notice };
}

/**
 * A goal is not needed to use the app: after the academic details, every question left is answered "skip", "not sure"
 * or "none" with no goal chosen, which creates the student. Goals are added later from the dashboard. A question this
 * can't skip is returned as it is, and the screen asks it.
 */
async function finishWithoutGoal(email: string, id: string, view: OnboardingView) {
  const fixed: Record<string, string> = { goal_mode: "dont_know", goal_choice: "explore", review: "build" };
  for (let i = 0; i < 20 && view.question; i++) {
    const q = view.question;
    const value = fixed[q.id] ?? (q.allow_skip ? "__skip__" : q.allow_not_sure ? "__not_sure__" : q.allow_none ? "__none__" : "");
    if (!value) break;
    const next = await orchestrator<OnboardingView>("POST", `${BASE}/${id}/answers`, { question_id: q.id, selected: [value] }, SLOW);
    view = await fillKnown(email, id, next);
  }
  return view;
}

/**
 * The goal questions again, for a student who has no need to repeat the academic details: those are answered from the
 * stored record, with nothing uploaded or typed, so commit keeps the courses already on it.
 */
export async function startExploring() {
  const s = await getSession();
  const studentId = s?.studentId;
  if (!s?.email || !studentId) throw new BackendError(401, "UNAUTHENTICATED", "Log in to continue.");
  const record = await gateway<{ programme_id: string; current_year: number; current_term: string; completed?: unknown[] }>(
    "GET", `/recommendation/students/${encodeURIComponent(studentId)}/record`);
  // The goal questions take the course history from the record and never ask for it, so it has to be there.
  if (semesterOfRecord(record.current_year, record.current_term) > 1 && !record.completed?.length) {
    throw new BackendError(409, "NO_COURSE_HISTORY", "Add your past courses first: upload your grade sheet from the dashboard, then explore goal paths.");
  }
  let view = await post("", { student_id: studentId });
  const id = encodeURIComponent(view.session_id);
  const known: Record<string, string> = { consent_uploads: "no", programme: record.programme_id,
    year_of_study: String(record.current_year), current_term: record.current_term,
    gradesheet_upload: "__skip__", manual_courses: "__skip__", cpi: "__skip__" };
  for (let i = 0; i < 8 && view.question && known[view.question.id]; i++) {
    const q = view.question;
    const value = known[q.id];
    const listed = value.startsWith("__") || q.id === "consent_uploads" || q.options.some((o) => o.value === value);
    view = await post(`/${id}/answers`, { question_id: q.id, selected: [listed ? value : OTHER], ...(listed ? {} : { other_text: value }) });
  }
  saveAccount(s.email, { onboardingSessionId: view.session_id, pendingCpi: undefined, pendingFix: undefined, pendingCourses: undefined, sheetSession: undefined });
  await setSession({ email: s.email, studentId, onboardingSessionId: view.session_id });
  return { started: true };
}

/** After the review is accepted the student exists: bind the account and the cookie to it. */
async function settle(email: string, view: OnboardingView) {
  const studentId = view.done ? view.progress.student_id : undefined;
  if (studentId) {
    saveAccount(email, { studentId, onboardingSessionId: undefined, sheetSession: undefined, pendingFix: undefined, pendingCourses: undefined });
    await setSession({ email, studentId });
  }
  return view;
}

export async function currentView() {
  const { email, id } = await requireSession();
  return settle(email, await fillKnown(email, id, await orchestrator<OnboardingView>("GET", `${BASE}/${id}`)));
}

export async function sendAnswer(answer: { question_id: string; selected: string[]; other_text?: string; value?: string }) {
  const { email, id } = await requireSession();
  try {
    return settle(email, await fillKnown(email, id, await orchestrator<OnboardingView>("POST", `${BASE}/${id}/answers`, answer, SLOW)));
  } catch (e) {
    // Already committed by an earlier request whose reply never arrived: its view names the student, so bind it.
    if (e instanceof BackendError && e.status === 409) {
      const view = await orchestrator<OnboardingView>("GET", `${BASE}/${id}`);
      if (view.done && view.progress.student_id) return settle(email, view);
    }
    // The screen was behind (an answer already saved, then sent again): show the question that is next instead of
    // the engine's internal "this screen asks X, not Y" (S5009, 2026-12-10)
    if (e instanceof BackendError && e.status === 422) {
      const view = await orchestrator<OnboardingView>("GET", `${BASE}/${id}`);
      if (view.question?.id !== answer.question_id) return settle(email, view);
    }
    throw e;
  }
}

export async function editAnswer(questionId: string) {
  const { id } = await requireSession();
  return orchestrator<OnboardingView>("POST", `${BASE}/${id}/edit/${encodeURIComponent(questionId)}`);
}

export async function goalReport() {
  const { id } = await requireSession();
  const r = await orchestrator<{ goal?: { resolved_name?: string | null; variant?: string | null } }>("GET", `${BASE}/${id}/report`);
  return { name: r.goal?.resolved_name ?? null, kind: r.goal?.variant ?? null };
}

/**
 * Programme names from the KB carry template noise ("B.Tech in Template for the BT program in Electrical
 * Engineering"); the screen sends "B.Tech, Electrical Engineering". Compare degree and branch words instead.
 */
const NOISE = /\b(template|for|the|bt|bs|program|programme|in|and|of)\b/g;
const degreeOf = (s: string) => (/\bb\.?\s?tech\b/i.test(s) ? "btech" : /\bb\.?\s?s\b|\bb\.?\s?sc\b/i.test(s) ? "bs" : "");
const branchWords = (s: string) =>
  s.toLowerCase().replace(/\bb\.?\s?(tech|s|sc)\b/g, " ").replace(/\bdepartment\b/g, " ").replace(/[^a-z ]/g, " ").replace(NOISE, " ").split(/\s+/).filter((w) => w.length > 2);
/** True when every branch word typed is in the programme name and the degree agrees ("Computer Science" fits CSE). */
function sameProgramme(label: string, typed: string) {
  const want = branchWords(typed);
  if (!want.length) return false;
  const have = new Set(branchWords(label));
  const d = degreeOf(typed);
  return (!d || degreeOf(label) === d) && want.every((w) => have.has(w));
}

/** The running term for a semester number: ODD runs July to December, EVEN January to June. */
function termFor(semester: number, now = new Date()) {
  const late = now.getMonth() >= 6;
  const year = now.getFullYear();
  return semester % 2 ? `${late ? year : year - 1}-ODD` : `${late ? year + 1 : year}-EVEN`;
}

/** The term semester `n` ran in, for a student now in semester `current`: each step back is half a year. */
export function pastTerm(n: number, current: number, now = new Date()) {
  let [year, half] = termFor(current, now).split("-") as [string | number, string];
  year = Number(year);
  for (let k = current; k > n; k--) [year, half] = half === "EVEN" ? [year - 1, "ODD"] : [year, "EVEN"];
  return `${year}-${half}`;
}

/** The semester a stored record is in: two per year, the EVEN term second. */
const semesterOfRecord = (year: number, term: string) => 2 * (year - 1) + (term.endsWith("EVEN") ? 2 : 1);

type SheetRow = { code: string; credits: number | null; grade: string | null; term: string; status: "completed" | "backlog" | "current" };
type Extraction = { courses?: SheetRow[]; cpi?: number | null; spi?: Record<string, number>; programme_hint?: string | null };

/** Turns the parsed course rows into the form's values: programme, batch, CPI, semester and each past semester. */
function formValues(ext: Extraction): GradesheetRead {
  const rows = ext.courses ?? [];
  // "2025-ODD" is July to December 2025, "2026-EVEN" January to June 2026; "SEM3" is a sheet without years
  const years = rows.flatMap((r) => {
    const m = /^(\d{4})-(ODD|EVEN)$/.exec(r.term);
    return m ? [Number(m[1]) - (m[2] === "EVEN" ? 1 : 0)] : [];
  });
  const entry = years.length ? Math.min(...years) : 0;
  const number = (term: string) => {
    const sem = /^SEM(\d+)$/.exec(term);
    if (sem) return Number(sem[1]);
    const m = /^(\d{4})-(ODD|EVEN)$/.exec(term);
    return m && entry ? (Number(m[1]) - entry) * 2 + (m[2] === "ODD" ? 1 : 0) : 0;
  };

  const cpi = ext.cpi ?? null;
  const scaleFits = matchesCpi(rows.filter((r) => r.status !== "current"), cpi);

  const terms = new Map<number, SheetRow[]>();
  for (const r of rows) {
    const n = number(r.term);
    if (n >= 1 && n <= 8) terms.set(n, [...(terms.get(n) ?? []), r]);
  }
  const sems: GradesheetRead["sems"] = {};
  let done = 0;
  let running = 0;
  for (const [n, list] of terms) {
    const past = list.filter((r) => r.status !== "current");
    if (!past.length) {
      running = Math.max(running, n);
      continue;
    }
    done = Math.max(done, n);
    const printed = ext.spi?.[list[0].term];
    const calculated = printed == null && scaleFits ? average(past) : null;
    const courses = past.map(({ code, grade, credits }) => ({ code, grade, credits }));
    sems[n] = {
      spi: printed != null ? String(printed) : calculated != null ? calculated.toFixed(2) : "",
      ...semesterCounts(courses),
      term: list[0].term,
      rows: courses,
      calculated: calculated != null,
    };
  }

  const hint = ext.programme_hint ?? "";
  return {
    course: SUPPORTED_PROGRAMMES.find((p) => sameProgramme(p, hint)) ?? "",
    batch: entry ? `${entry}–${entry + 4}` : "",
    cgpa: cpi != null ? String(cpi) : "",
    semester: running || (done ? Math.min(done + 1, 8) : 0),
    sems,
    scaleFits,
  };
}

const gone = (e: unknown) => e instanceof BackendError && (e.status === 404 || e.status === 409);

const post = (path: string, body?: Parameters<typeof orchestrator>[2]) => orchestrator<OnboardingView>("POST", `${BASE}${path}`, body);

/** A new session under the id the email asks for ("s5002@…" asks for student S5002; a taken id gets another). */
async function newSession(email: string) {
  const local = email.split("@")[0].toUpperCase();
  try {
    return await post("", /^S\d{1,8}$/.test(local) ? { new_student_id: local } : {});
  } catch (e) {
    if (!(e instanceof BackendError && e.status === 409)) throw e;
    return post("", {});
  }
}

/**
 * The service records an upload as the grade sheet answer only when that is the next question, so the questions
 * before it get placeholder answers. Continue goes back and answers them with what the student chose.
 */
async function reachUpload(view: OnboardingView) {
  const id = encodeURIComponent(view.session_id);
  for (let i = 0; i < 6 && view.question; i++) {
    const q = view.question;
    if (!["consent_uploads", "programme", "year_of_study", "current_term"].includes(q.id)) break;
    const value = q.id === "consent_uploads" ? "yes" : q.options[0].value;
    view = await post(`/${id}/answers`, { question_id: q.id, selected: [value] });
  }
  return view;
}

const AGAIN = () => new BackendError(409, "SHEET_AGAIN", "Choose your grade sheet again.");

/** Reopens the questions the academic details screen answers, in the session that read the grade sheet. */
async function reopen(sessionId: string, useSheet: boolean) {
  const id = encodeURIComponent(sessionId);
  const ids = ["programme", "year_of_study", "current_term", "gradesheet_confirm", "cpi", ...(useSheet ? [] : ["gradesheet_upload"])];
  // editing a question that has no answer yet does nothing
  for (const q of ids) await post(`/${id}/edit/${q}`);
  return orchestrator<OnboardingView>("GET", `${BASE}/${id}`);
}

/**
 * Answers the academic facts from the screen. With a grade sheet read earlier, its session is carried on, so the
 * file is not read a second time; `sheet: false` drops a sheet the student removed. `corrections` are course rows.
 */
export async function startOnboarding(input: { course: string; semester: number; cpi?: string; sheet: boolean; corrections: string[]; courses: string[] }) {
  const { email } = await requireAccount();
  const kept = findAccount(email)?.sheetSession;
  if (input.sheet && !kept) throw AGAIN();
  let view: OnboardingView | undefined;
  if (kept) {
    try {
      view = await reopen(kept, input.sheet);
    } catch (e) {
      if (!gone(e)) throw e;
      if (input.sheet) throw AGAIN();
    }
  }
  view ??= await newSession(email);
  const id = encodeURIComponent(view.session_id);
  // A first-semester student has no CPI yet: the chat skips the question instead of asking for one.
  saveAccount(email, {
    onboardingSessionId: view.session_id,
    pendingCpi: input.semester === 1 ? NO_CPI_YET : input.cpi,
    pendingFix: input.sheet ? input.corrections : undefined,
    pendingCourses: !input.sheet && input.courses.length ? input.courses : undefined,
  });
  await setSession({ email, onboardingSessionId: view.session_id });

  const answer = async (selected: string[], other_text?: string) => {
    view = await post(`/${id}/answers`, { question_id: view!.question!.id, selected, ...(other_text ? { other_text } : {}) });
  };
  const pick = async (wanted: (o: { value: string; label: string }) => boolean, typed: string) => {
    const hit = view!.question!.options.find(wanted);
    await answer([hit?.value ?? OTHER], hit ? undefined : typed);
  };

  // The service asks these in a fixed order; stop at anything unexpected and let the chat ask it.
  const year = String(Math.ceil(input.semester / 2));
  const term = termFor(input.semester);
  for (let i = 0; i < 6 && view.question; i++) {
    const q = view.question.id;
    if (q === "consent_uploads") await answer(["no"]);
    else if (q === "programme") {
      // A course with no curriculum can't get a plan: say so here, not at the last step ("programme is needed").
      const hit = view.question.options.find((o) => sameProgramme(o.label, input.course));
      if (!hit) {
        const names = view.question.options.map((o) => o.label.replace(/\s*template for (the )?(bt|bs) program(me)? in\s*/i, " ").replace(/\s+/g, " ").trim());
        throw new BackendError(422, "PROGRAMME_NOT_SUPPORTED",
          `Polaris can’t plan for “${input.course}” yet: there is no curriculum for it. Pick one of: ${[...new Set(names)].join(", ")}.`);
      }
      await answer([hit.value]);
    }
    else if (q === "year_of_study") await pick((o) => o.value === year, year);
    else if (q === "current_term") await pick((o) => o.value === term, term);
    else if (q === "gradesheet_upload" && !input.sheet) await answer([SKIP]);
    else break;
  }
  if (input.sheet && view.question?.id !== "gradesheet_confirm") throw AGAIN();
  return { view: await settle(email, await finishWithoutGoal(email, id, await fillKnown(email, id, view))) };
}

/**
 * Reads a gradesheet to fill the academic details form. The session that read it is kept on the account and Continue
 * carries on with it, so the file is read once. Uploading is the consent to read it. A scan is read only when
 * ONBOARDING_OCR is set in the backend's .env (local = on this machine, D105; mistral = outside OCR), see D80.
 */
/**
 * The same reading for a student who already exists (the dashboard's upload). It uses a throwaway session that is
 * never committed. The caller saves the rows to the record.
 */
export async function readStudentSheet(file: { name: string; bytes: ArrayBuffer }) {
  const view = await reachUpload(await post("", {}));
  return extractSheet(view.session_id, file);
}

async function extractSheet(sessionId: string, file: { name: string; bytes: ArrayBuffer }) {
  const res = await orchestrator<{ upload: { status: string; message?: string; extraction?: Extraction } }>(
    "POST", `${BASE}/${encodeURIComponent(sessionId)}/uploads/gradesheet`, undefined,
    { raw: file.bytes, query: { filename: file.name }, ...SLOW });
  const ext = res.upload.extraction;
  if (res.upload.status !== "extracted" || !ext?.courses?.length) {
    throw new BackendError(422, "UNREADABLE", res.upload.message || "No course rows could be read from that file.");
  }
  return formValues(ext);
}

export async function readGradesheet(file: { name: string; bytes: ArrayBuffer }) {
  const { email } = await requireAccount();
  let view: OnboardingView | undefined;
  const kept = findAccount(email)?.sheetSession;
  if (kept) {
    try {
      view = await reachUpload(await orchestrator<OnboardingView>("GET", `${BASE}/${encodeURIComponent(kept)}`));
    } catch (e) {
      if (!gone(e)) throw e;
    }
  }
  view ??= await reachUpload(await newSession(email));
  saveAccount(email, { sheetSession: view.session_id });
  return extractSheet(view.session_id, file);
}
