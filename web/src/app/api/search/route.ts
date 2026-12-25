import { handle } from "@/server/backend/http";
import { search } from "@/server/backend/projections/activity";
import { requireStudent } from "@/server/backend/session";

/** S01: courses, goals, careers and skills matching the text (the knowledge base's matcher). */
export function GET(request: Request) {
  return handle(async () => {
    await requireStudent();
    return search(new URL(request.url).searchParams.get("q") ?? "");
  });
}
