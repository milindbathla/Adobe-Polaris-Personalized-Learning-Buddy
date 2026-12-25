import { randomBytes } from "node:crypto";
import { NextResponse } from "next/server";
import { authorizeUrl, isConfigured, OAUTH_PROVIDERS, type OAuthProvider } from "@/server/accounts/oauth";

/** Sends the browser to the provider; a short-lived cookie holds the state and nonce the callback must see again. */
export async function GET(request: Request, { params }: { params: Promise<{ provider: string }> }) {
  const provider = (await params).provider as OAuthProvider;
  const back = (error: string) => NextResponse.redirect(new URL(`/login?error=${error}`, request.url));
  if (!OAUTH_PROVIDERS.includes(provider) || !isConfigured(provider)) return back("provider_off");
  const state = randomBytes(16).toString("hex");
  const nonce = randomBytes(16).toString("hex");
  const res = NextResponse.redirect(authorizeUrl(provider, state, nonce));
  res.cookies.set("compass_oauth", JSON.stringify({ state, nonce, provider }), { httpOnly: true, sameSite: provider === "apple" ? "none" : "lax", secure: provider === "apple" || (process.env.OAUTH_REDIRECT_BASE?.startsWith("https") ?? false), path: "/", maxAge: 600 });
  return res;
}
