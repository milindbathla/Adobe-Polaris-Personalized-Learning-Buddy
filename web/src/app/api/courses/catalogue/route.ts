import { handle } from "@/server/backend/http";
import { searchCatalogue } from "@/server/backend/registration";
import { requireStudent } from "@/server/backend/session";

/** Catalogue courses matching ?q= (code or title words), this term's offerings first. ?have= lists the semester's
 *  courses, so each match can say why it cannot be added to them. */
export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  return handle(async () => searchCatalogue(await requireStudent(), params.get("q") ?? "", params.get("have")?.split(",") ?? []));
}
