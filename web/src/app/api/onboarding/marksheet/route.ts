import { unavailable } from "@/server/backend/http";

/** ONB-005: the onboarding service reads university gradesheets and resumes, not Class 10/12 marksheets, and the
 *  original screen sends only a file name. */
export function POST() {
  return unavailable("Reading school marksheets");
}
