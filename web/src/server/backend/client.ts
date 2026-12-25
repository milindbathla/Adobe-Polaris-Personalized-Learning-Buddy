/**
 * Typed calls to the two Python services. Server-only.
 *
 * Gateway: every response is an envelope, {ok: true, tool, result} or {ok: false, tool, error, message}; HTTP 200 is
 * not enough to mean success, so the envelope is checked. Orchestrator: plain JSON, FastAPI errors as {detail}.
 * Every failure becomes a BackendError with an HTTP status the browser adapter can pass on unchanged.
 */
import { backendConfig } from "./config";
import { webSettings } from "./settings";

export class BackendError extends Error {
  constructor(public status: number, public code: string, message: string, public retryable = false) {
    super(message);
  }
}

type Json = Record<string, unknown> | unknown[] | string | number | boolean | null;

interface CallOptions {
  /** Raw request body (an upload); sent as application/octet-stream instead of JSON. */
  raw?: ArrayBuffer;
  query?: Record<string, string | number | boolean | undefined | null>;
  timeoutMs?: number;
}

function withQuery(path: string, query?: CallOptions["query"]) {
  if (!query) return path;
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  const s = qs.toString();
  return s ? `${path}${path.includes("?") ? "&" : "?"}${s}` : path;
}

/** A real NUL character in any string of the body (the typed text "\\u0000" is fine). */
function hasNul(v: unknown): boolean {
  if (typeof v === "string") return v.includes("\u0000");
  return !!v && typeof v === "object" && Object.values(v).some(hasNul);
}

async function send(base: string, key: string, method: string, path: string, body?: Json, opts: CallOptions = {}) {
  // The database cannot hold NUL characters: refuse them here rather than let the write fail with a 500.
  if (/\u0000|%00/.test(withQuery(path, opts.query)) || hasNul(body)) {
    throw new BackendError(422, "INVALID_ARGUMENTS", "That text has a character that can’t be saved.");
  }
  const headers: Record<string, string> = { "X-Agent-Name": "compass-web" };
  if (key) headers.Authorization = `Bearer ${key}`;
  let payload: BodyInit | undefined;
  if (opts.raw) {
    headers["Content-Type"] = "application/octet-stream";
    payload = opts.raw;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  try {
    return await fetch(`${base}${withQuery(path, opts.query)}`, {
      method, headers, body: payload, cache: "no-store",
      signal: AbortSignal.timeout(opts.timeoutMs ?? backendConfig.timeoutMs),
    });
  } catch (e) {
    const timeout = e instanceof Error && e.name === "TimeoutError";
    throw new BackendError(timeout ? 504 : 503, timeout ? "BACKEND_TIMEOUT" : "BACKEND_UNAVAILABLE",
      timeout ? "The learning service took too long to answer." : "The learning service is not reachable.", true);
  }
}

/**
 * A 401 from a service means this server's key is wrong or missing, not that the student is logged out: passing it on
 * would make the browser leave for the log-in page.
 */
function checkServiceKey(res: Response) {
  if (res.status !== 401) return;
  console.error(`backend refused the service key: ${res.url} (check BUDDY_ORCH_KEY / BUDDY_GATEWAY_KEY)`);
  throw new BackendError(502, "BACKEND_AUTH", "The learning service had a problem. Please try again.");
}

async function readJson(res: Response): Promise<unknown> {
  const text = await res.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    throw new BackendError(502, "BAD_BACKEND_RESPONSE", "The learning service had a problem. Please try again.");
  }
}

/* ------------------------------------------------------------------ read cache
 * One dashboard load used to make dozens of gateway calls, most of them the same read made by several cards (the
 * plan, the gap list, the assessment record, the calendar history, syllabi). These reads are kept for a short time
 * (config/thresholds.yaml web.cache.ttl_ms) and shared, including while still in flight. A write made through the
 * adapter clears that student's reads at once; any orchestrator write (a chat turn, an onboarding answer) clears
 * everything, because the orchestrator may have changed the calendar or plan behind the adapter's back. Quiz
 * sessions, generation jobs and other live state are not on the list, so they are always read fresh.
 */
const CACHEABLE = [
  /^\/recommendation\/students\/[^/?]+\/(plan|gaps|record)(\?|$)/,
  /^\/recommendation\/catalogue\//,
  /^\/assessment\/students\/[^/?]+(\/signals)?(\?|$)/,
  /^\/assessment\/courses\/[^/?]+(\?|$)/,
  /^\/assessment\/items\/[^/?]+(\?|$)/,
  /^\/calendar\/students\/[^/?]+\/history(\?|$)/,
];
const reads = new Map<string, { at: number; value: Promise<unknown> }>();

function studentOf(path: string) {
  return /\/students\/([^/?]+)/.exec(path)?.[1] ?? null;
}

/** Drops the cached reads of one student (or every read with no argument). */
export function invalidateReads(studentId?: string) {
  if (!studentId) return reads.clear();
  const seg = `/students/${encodeURIComponent(studentId)}`;
  for (const key of [...reads.keys()]) if (key.includes(seg)) reads.delete(key);
}

/** Agent Gateway call; returns the envelope's `result`. Allow-listed reads are cached briefly (see above). */
export async function gateway<T = unknown>(method: string, path: string, body?: Json, opts?: CallOptions): Promise<T> {
  const key = withQuery(path, opts?.query);
  if (method !== "GET") {
    const sid = studentOf(path);
    const clear = () => sid && invalidateReads(decodeURIComponent(sid));
    clear();
    // again once the write is done: a read made while it ran may have cached the old state
    try {
      return await callGateway<T>(method, path, body, opts);
    } finally {
      clear();
    }
  }
  if (!CACHEABLE.some((re) => re.test(key))) return callGateway<T>(method, path, body, opts);
  const hit = reads.get(key);
  if (hit && Date.now() - hit.at < webSettings().cache.ttlMs) return structuredClone(await hit.value) as T;
  const value = callGateway<T>(method, path, body, opts);
  reads.set(key, { at: Date.now(), value });
  // a failed read is not kept: the next caller tries again
  value.catch(() => reads.get(key)?.value === value && reads.delete(key));
  // every caller gets its own copy, so one card sorting or editing a list cannot change another card's data
  return structuredClone(await value) as T;
}

async function callGateway<T>(method: string, path: string, body?: Json, opts?: CallOptions): Promise<T> {
  const res = await send(backendConfig.gatewayUrl, backendConfig.gatewayKey, method, path, body, opts);
  checkServiceKey(res);
  const data = (await readJson(res)) as { ok?: boolean; result?: T; error?: string; message?: string } | null;
  if (data && data.ok === true) return data.result as T;
  const status = res.ok ? 422 : res.status;
  // a 500's message is an internal exception: not for the student
  const shown = status === 500 ? "The learning service had a problem. Please try again."
    : /^Invalid isoformat/.test(data?.message ?? "") ? "That date is not valid." : data?.message ?? `Gateway error (${res.status})`;
  throw new BackendError(status, data?.error ?? `HTTP_${res.status}`, shown,
    status >= 500);
}

/** Orchestrator call; returns the JSON body. A write may change the calendar or plan, so it clears the read cache. */
export async function orchestrator<T = unknown>(method: string, path: string, body?: Json, opts?: CallOptions): Promise<T> {
  return service<T>(backendConfig.orchUrl, backendConfig.orchKey, method, path, body, opts);
}

/** Chat agent call (chat turns, cards, transcript): the same contract the orchestrator's chat endpoints had. A card
 *  the student accepts may change the calendar or plan, so it clears the read cache like an orchestrator write. */
export async function chatAgent<T = unknown>(method: string, path: string, body?: Json, opts?: CallOptions): Promise<T> {
  return service<T>(backendConfig.agentUrl, backendConfig.agentKey, method, path, body, opts);
}

async function service<T>(base: string, key: string, method: string, path: string, body?: Json, opts?: CallOptions): Promise<T> {
  if (method !== "GET") invalidateReads();
  let res: Response;
  try {
    res = await send(base, key, method, path, body, opts);
  } finally {
    // again once it is done: a chat turn takes seconds, and reads made meanwhile may hold the old calendar or plan
    if (method !== "GET") invalidateReads();
  }
  checkServiceKey(res);
  const data = await readJson(res);
  if (res.ok) return data as T;
  const detail = (data as { detail?: unknown } | null)?.detail;
  const message = res.status === 500 ? "The learning service had a problem. Please try again." : typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : `Orchestrator error (${res.status})`;
  throw new BackendError(res.status, `HTTP_${res.status}`, message, res.status >= 500);
}
