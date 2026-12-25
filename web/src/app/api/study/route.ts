import { BackendError } from "@/server/backend/client";
import { handle, isoWithZone, readBody } from "@/server/backend/http";
import { studiedThisWeek } from "@/server/backend/projections/progress";
import { requireStudent } from "@/server/backend/session";
import { optId, studyOverview, wb } from "@/server/backend/workbook";

const PERIODS = ["week", "month", "year", "overall"];
const course = (v: unknown) => (typeof v === "string" && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(v) ? v : undefined);
const text = (v: unknown, max: number) => (typeof v === "string" ? v.trim().slice(0, max) : "");

/** PROG-005: saved study time (timer runs, logged sessions, study blocks done), the running timer and the streak. */
export async function GET(request: Request) {
  return handle(async () => {
    const query = new URL(request.url).searchParams;
    const period = query.get("period") ?? "week";
    if (!PERIODS.includes(period)) throw new BackendError(422, "INVALID_ARGUMENTS", "period must be week, month, year or overall");
    const sid = await requireStudent();
    // only for the Dashboard's line: it reads the calendar too, and the timer asks for this route on every page
    if (query.get("studied") !== "1") return studyOverview(sid, period);
    const [overview, studied] = await Promise.all([studyOverview(sid, period), studiedThisWeek(sid).catch(() => null)]);
    return { ...overview, studied };
  });
}

/** action: start | stop (the study timer) | log (a session after the fact). */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const idem_key = optId(b.requestKey, "requestKey");
    if (b.action === "start") return wb(sid, "POST", "/study/start", { course_code: course(b.courseCode), topic: text(b.topic, 200), idem_key });
    if (b.action === "stop") return wb(sid, "POST", "/study/stop", { note: text(b.note, 2000), idem_key });
    if (b.action === "log") {
      const minutes = Number(b.minutes);
      if (!Number.isFinite(minutes) || minutes < 1 || minutes > 720) throw new BackendError(422, "INVALID_ARGUMENTS", "minutes must be 1 to 720");
      return wb(sid, "POST", "/study", { started_at: isoWithZone(b.startedAt, "startedAt"), minutes, course_code: course(b.courseCode),
        topic: text(b.topic, 200), note: text(b.note, 2000), idem_key });
    }
    throw new BackendError(422, "INVALID_ARGUMENTS", "action must be start, stop or log");
  });
}
