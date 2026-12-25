import { gateway } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

const at = (sid: string) => `/recommendation/students/${encodeURIComponent(sid)}`;
interface Prefs { hours_per_week: number | null; study_windows: { days: number[]; start: string; end: string }[] }

/** The saved study hours (the total of the free slots; null until slots are saved) and windows, for the "Schedule my week" picker. An empty patch just returns them. */
export function GET() {
  return handle(async () => {
    const sid = await requireStudent();
    const r = await gateway<{ preferences: Prefs }>("PATCH", `${at(sid)}/preferences`, { patch: {}, replan: false });
    return { hours: r.preferences.hours_per_week, windows: r.preferences.study_windows };
  });
}

/** Body: {windows}. Saves the study windows, then builds the week from the plan (replan schedule.requested). */
export function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const windows = Array.isArray(b.windows) ? b.windows : [];
    if (windows.length) await gateway("PATCH", `${at(sid)}/preferences`, { patch: { study_windows: windows }, replan: false });
    await gateway("POST", `${at(sid)}/replan`, { event: "schedule.requested", include_plan: false }, { timeoutMs: 120_000 });
    return { ok: true };
  });
}
