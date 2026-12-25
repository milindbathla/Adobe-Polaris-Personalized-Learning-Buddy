import { handle } from "@/server/backend/http";
import { isConfigured, OAUTH_PROVIDERS } from "@/server/accounts/oauth";

/** Which sign-in providers are switched on here: the login buttons are enabled for these only. */
export function GET() {
  return handle(async () => Object.fromEntries(OAUTH_PROVIDERS.map((p) => [p, isConfigured(p)])));
}
