import { BackendError } from "@/server/backend/client";
import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { SUPPORT_AREAS as AREAS } from "@/lib/support";
import { addSupportItem, supportItemsOf, type SupportItem, type SupportKind } from "@/server/support/store";

/** What the browser sees: the item without the student id (it is the caller's own). */
const shown = (i: SupportItem) => ({ id: i.id, at: i.at, kind: i.kind, area: i.area, rating: i.rating, text: i.text });

/** Settings > Support: the student's own issue reports and feedback. */
export async function GET() {
  return handle(async () => supportItemsOf(await requireStudent()).map(shown));
}

/** Body: { kind: "issue" | "feedback", text, area? (issue), rating? 1-5 (feedback), page? }. Saved locally only. */
export async function POST(request: Request) {
  return handle(async () => {
    const studentId = await requireStudent();
    const b = await readBody(request);
    const kind = b.kind as SupportKind;
    if (kind !== "issue" && kind !== "feedback") throw new BackendError(422, "INVALID_ARGUMENTS", "kind must be issue or feedback");
    const text = str(b.text, "text", 2000).trim();
    if (text.length < 5) throw new BackendError(422, "INVALID_ARGUMENTS", "Write a few words so it can be followed up.");
    const area = kind === "issue" && typeof b.area === "string" && AREAS.includes(b.area) ? b.area : undefined;
    const rating = kind === "feedback" && Number.isInteger(b.rating) && (b.rating as number) >= 1 && (b.rating as number) <= 5
      ? (b.rating as number) : undefined;
    const page = typeof b.page === "string" && /^\/[\w/?=&-]{0,120}$/.test(b.page) ? b.page : undefined;
    return shown(addSupportItem({ kind, studentId, text, area, rating, page }));
  }, 201);
}
