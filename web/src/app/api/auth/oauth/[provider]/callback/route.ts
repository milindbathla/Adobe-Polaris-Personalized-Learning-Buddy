import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { findAccount, saveAccount } from "@/server/accounts/store";
import { identify, isConfigured, OAUTH_PROVIDERS, type OAuthProvider } from "@/server/accounts/oauth";
import { readDetails } from "@/server/accounts/rules";
import { setSession } from "@/server/backend/session";

/** Finishes sign-in: an existing account is logged in, a new email gets an account (no password) and goes on to onboarding. */
async function finish(request: Request, provider: string, code: string | null, state: string | null) {
  const to = (path: string) => NextResponse.redirect(new URL(path, process.env.OAUTH_REDIRECT_BASE ?? request.url), 303);
  const jar = await cookies();
  const saved = JSON.parse(jar.get("compass_oauth")?.value ?? "{}") as { state?: string; nonce?: string; provider?: string };
  if (!OAUTH_PROVIDERS.includes(provider as OAuthProvider) || !isConfigured(provider as OAuthProvider)) return to("/login?error=provider_off");
  if (!code || !state || saved.state !== state || saved.provider !== provider) return to("/login?error=oauth_failed");
  const who = await identify(provider as OAuthProvider, code, saved.nonce ?? "").catch(() => null);
  if (!who) return to("/login?error=oauth_failed");
  const account = findAccount(who.email) ?? saveAccount(who.email, readDetails({ name: who.name }));
  await setSession({ email: account.email, studentId: account.studentId, onboardingSessionId: account.onboardingSessionId });
  const res = to(account.studentId ? "/dashboard" : "/onboarding");
  res.cookies.delete("compass_oauth");
  return res;
}

export async function GET(request: Request, { params }: { params: Promise<{ provider: string }> }) {
  const q = new URL(request.url).searchParams;
  return finish(request, (await params).provider, q.get("code"), q.get("state"));
}

/** Apple answers with a form post. */
export async function POST(request: Request, { params }: { params: Promise<{ provider: string }> }) {
  const f = await request.formData();
  return finish(request, (await params).provider, String(f.get("code") ?? "") || null, String(f.get("state") ?? "") || null);
}
