/**
 * Sign in with Microsoft, Google or Apple (OpenID Connect, authorization-code flow). Server-only.
 *
 * Off unless OAUTH_ENABLED=1 AND the provider has its keys: CLAUDE.md section 2 allows no outbound call except the
 * LLM provider, so a build with no keys never contacts these hosts and the buttons stay disabled. Env per provider
 * (NAME = GOOGLE | MICROSOFT | APPLE): OAUTH_<NAME>_CLIENT_ID and OAUTH_<NAME>_CLIENT_SECRET. Apple's secret is the
 * signed JWT Apple documents (generate it outside the app). OAUTH_REDIRECT_BASE is the site's public address.
 */
export const OAUTH_PROVIDERS = ["microsoft", "google", "apple"] as const;
export type OAuthProvider = (typeof OAUTH_PROVIDERS)[number];

const ENDPOINTS: Record<OAuthProvider, { authorize: string; token: string; scope: string; extra?: Record<string, string> }> = {
  google: { authorize: "https://accounts.google.com/o/oauth2/v2/auth", token: "https://oauth2.googleapis.com/token", scope: "openid email profile" },
  microsoft: { authorize: "https://login.microsoftonline.com/common/oauth2/v2.0/authorize", token: "https://login.microsoftonline.com/common/oauth2/v2.0/token", scope: "openid email profile" },
  apple: { authorize: "https://appleid.apple.com/auth/authorize", token: "https://appleid.apple.com/auth/token", scope: "name email", extra: { response_mode: "form_post" } },
};

const keys = (p: OAuthProvider) => {
  const name = p.toUpperCase();
  return { id: process.env[`OAUTH_${name}_CLIENT_ID`] ?? "", secret: process.env[`OAUTH_${name}_CLIENT_SECRET`] ?? "" };
};

export const isConfigured = (p: OAuthProvider) => process.env.OAUTH_ENABLED === "1" && !!keys(p).id && !!keys(p).secret;
export const redirectUri = (p: OAuthProvider) => `${process.env.OAUTH_REDIRECT_BASE ?? "http://localhost:3000"}/api/auth/oauth/${p}/callback`;

export function authorizeUrl(p: OAuthProvider, state: string, nonce: string) {
  const e = ENDPOINTS[p];
  const q = new URLSearchParams({ client_id: keys(p).id, redirect_uri: redirectUri(p), response_type: "code", scope: e.scope, state, nonce, ...e.extra });
  return `${e.authorize}?${q}`;
}

/** Trades the code for the signed-in person's email (and name, when the provider gives one). */
export async function identify(p: OAuthProvider, code: string, nonce: string) {
  const res = await fetch(ENDPOINTS[p].token, {
    method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, cache: "no-store", signal: AbortSignal.timeout(15_000),
    body: new URLSearchParams({ grant_type: "authorization_code", code, redirect_uri: redirectUri(p), client_id: keys(p).id, client_secret: keys(p).secret }),
  });
  const body = (await res.json().catch(() => ({}))) as { id_token?: string };
  if (!res.ok || !body.id_token) return null;
  // The token came straight from the provider's token endpoint over TLS, so its claims are read without a second signature check.
  const claims = JSON.parse(Buffer.from(body.id_token.split(".")[1] ?? "", "base64url").toString() || "{}") as
    { email?: string; email_verified?: boolean | string; name?: string; aud?: string; nonce?: string };
  const verified = claims.email_verified === undefined || claims.email_verified === true || claims.email_verified === "true";
  if (!claims.email || !verified || claims.aud !== keys(p).id || claims.nonce !== nonce) return null;
  return { email: claims.email.trim().toLowerCase(), name: claims.name };
}
