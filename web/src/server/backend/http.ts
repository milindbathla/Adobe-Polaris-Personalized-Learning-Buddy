/**
 * Route-handler helpers. One error shape for the browser: {code, message, retryable}, with the backend's status
 * (401 no session, 403 foreign object, 404 unknown, 409 state / version conflict, 413 / 415 upload, 422 invalid
 * or refused, 503 / 504 unavailable). Nothing falls back to fixture data.
 */
import { headers } from "next/headers";
import { BackendError } from "./client";

/** A browser sends Origin with cross-site requests and with same-site writes; one naming another host is refused. */
async function checkOrigin() {
  const h = await headers();
  const origin = h.get("origin");
  if (!origin) return;
  const host = h.get("x-forwarded-host") ?? h.get("host");
  if (!URL.canParse(origin) || new URL(origin).host !== host) {
    throw new BackendError(403, "BAD_ORIGIN", "That request came from another site.");
  }
}

export function errorResponse(e: unknown) {
  if (e instanceof BackendError) {
    return Response.json({ code: e.code, message: e.message, retryable: e.retryable }, { status: e.status });
  }
  console.error("adapter error", e);
  return Response.json({ code: "INTERNAL_ERROR", message: "Something went wrong on the server.", retryable: false },
    { status: 500 });
}

/** Runs a handler and maps any thrown error to the shared JSON error response. */
export async function handle(fn: () => Promise<unknown>, status = 200): Promise<Response> {
  try {
    await checkOrigin();
    const out = await fn();
    return out instanceof Response ? out : Response.json(out, { status });
  } catch (e) {
    return errorResponse(e);
  }
}

/** For features with no backend endpoint yet: an explicit, honest 501 instead of sample data. */
export function unavailable(feature: string) {
  return Response.json({ code: "NOT_AVAILABLE", message: `${feature} is not available yet: the backend has no API for it.`,
    retryable: false }, { status: 501 });
}

export async function readBody<T = Record<string, unknown>>(request: Request): Promise<T> {
  const body = await request.json().catch(() => null);
  if (!body || typeof body !== "object") throw new BackendError(400, "INVALID_REQUEST", "Expected a JSON object body.");
  return body as T;
}

export function str(v: unknown, field: string, max = 2000): string {
  if (typeof v !== "string" || !v.trim()) throw new BackendError(422, "INVALID_ARGUMENTS", `${field} is required`);
  return v.trim().slice(0, max);
}

/** An ISO date-time that carries its zone (the calendar refuses naive times). */
export function isoWithZone(v: unknown, field: string) {
  const s = str(v, field, 40);
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/.test(s) || Number.isNaN(Date.parse(s))) {
    throw new BackendError(422, "INVALID_ARGUMENTS", `${field} must be an ISO date-time with a time zone`);
  }
  return s;
}
