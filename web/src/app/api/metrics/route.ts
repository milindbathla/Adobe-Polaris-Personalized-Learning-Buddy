import { gateway } from "@/server/backend/client";
import { handle, readBody } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

const FIELDS = ["kind", "value", "ref", "skill", "before", "after", "understood", "corrected"] as const;

/**
 * Product metrics events, stored in student.metric_event by the workbook service, which checks every field.
 * Body: { kind: "exposure" | "app_open" | "rating" | "nps" | "mastery" | "explain_correct", value?, ref?, skill?, before?,
 * after?, understood?, corrected? }. The student is the caller's own.
 */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const b = await readBody(request);
    const event = Object.fromEntries(FIELDS.filter((f) => b[f] !== undefined).map((f) => [f, b[f]]));
    // not through wb(): this is a plain log, and the service refuses the "actor" field wb() adds
    return gateway("POST", `/workbook/students/${encodeURIComponent(sid)}/metrics`, event);
  }, 201);
}
