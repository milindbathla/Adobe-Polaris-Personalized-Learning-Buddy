import { handle } from "@/server/backend/http";
import { counts } from "@/server/backend/projections/workbook";
import { requireStudent } from "@/server/backend/session";

/** WB01: tab counts; null where no backend store exists (notes, assignments, the quiz session list). */
export function GET() {
  return handle(async () => counts(await requireStudent()));
}
