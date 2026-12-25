import { handle } from "@/server/backend/http";
import { clearSession } from "@/server/backend/session";

/** A04: ends the demo session. The client also clears its per-student drafts. */
export async function POST() {
  return handle(async () => {
    await clearSession();
    return { signedOut: true };
  });
}
