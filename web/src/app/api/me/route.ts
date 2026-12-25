import { handle } from "@/server/backend/http";
import { profile } from "@/server/backend/profile";
import { getSession, requireStudent } from "@/server/backend/session";
import { withIdentity } from "@/server/accounts/identity";

/** P01: the bound student's profile, with the name and email the student entered. */
export function GET() {
  return handle(async () => {
    const user = await profile(await requireStudent());
    return withIdentity(user, (await getSession())?.email);
  });
}
