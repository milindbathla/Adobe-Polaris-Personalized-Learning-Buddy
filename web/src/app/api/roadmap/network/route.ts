import { unavailable } from "@/server/backend/http";

/** NE01: no backend stores people (alumni, faculty, industry contacts), so there is nothing to show. */
export function GET() {
  return unavailable("The people network");
}
