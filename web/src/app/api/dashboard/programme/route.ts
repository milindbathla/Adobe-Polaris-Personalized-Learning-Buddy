import { handle } from "@/server/backend/http";
import { programmeTerms } from "@/server/backend/profile";
import { requireStudent } from "@/server/backend/session";

/** How many semesters the programme runs, from the KB. null when the backend does not offer it. */
export function GET() {
  return handle(async () => {
    await requireStudent();
    return { semesters: await programmeTerms() };
  });
}
