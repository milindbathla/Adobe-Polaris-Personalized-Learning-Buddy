/**
 * Browser client for the same-origin adapter routes under /api. The adapter (src/server/backend) talks to the Python
 * services with server-only keys; the browser never calls them directly and never sends a student id.
 *
 * Errors keep the "Request failed (<status>): <path>" prefix existing screens match on, and carry the adapter's
 * {code, message} so a screen can tell "not available yet" (501 NOT_AVAILABLE) from a failure.
 */
export class ApiError extends Error {
  constructor(public status: number, public code: string, public detail: string, path: string) {
    super(`Request failed (${status}): ${path}${detail ? ` · ${detail}` : ""}`);
  }

  get notAvailable() {
    return this.status === 501 || this.code === "NOT_AVAILABLE";
  }
}

/*
 * Last answer and running request per GET path, so a screen opened again shows at once and components asking for the
 * same thing share one request. Memory only: it is per-student data, and logging out reloads the page.
 */
const answers = new Map<string, unknown>();
const running = new Map<string, Promise<unknown>>();
/** Never kept: polled, searched, or seeding a form or session that must start from the stored copy. */
const VOLATILE = /\/attempt|\/teachback\/|[?&]q=|documents\/jobs|\/me\/profile|\/workbook\/notes\/|flashcards/;
let writes = 0;

/** Every write goes through this: what was read before it may no longer be true. */
function forgetAll() {
  writes++;
  answers.clear();
  running.clear();
}

export const cached = <T,>(path: string) => answers.get(path) as T | undefined;
export const keep = (path: string, data: unknown) => { if (!VOLATILE.test(path) && typeof window !== "undefined") answers.set(path, data); };
/** The next read of this path starts a new request instead of joining an older one. */
export const refetch = (path: string) => { running.delete(path); };

export function read<T>(path: string): Promise<T> {
  let p = running.get(path) as Promise<T> | undefined;
  if (!p) {
    const before = writes;
    const mine: Promise<T> = api<T>(path)
      .then((d) => { if (before === writes) keep(path, d); return d; })
      .finally(() => { if (running.get(path) === mine) running.delete(path); });
    running.set(path, (p = mine));
  }
  return p;
}

// Registered on import, so it runs before the screens' own listeners ask again.
if (typeof window !== "undefined") window.addEventListener("buddy:changed", forgetAll);

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const write = !!init?.method && init.method !== "GET";
  if (write) forgetAll();
  try {
    return await send<T>(path, init);
  } finally {
    if (write) forgetAll();
  }
}

async function send<T>(path: string, init?: RequestInit): Promise<T> {
  const raw = init?.body instanceof Blob || init?.body instanceof ArrayBuffer || init?.body instanceof FormData;
  const res = await fetch(path, {
    ...init,
    headers: raw ? init?.headers : { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null) as { code?: string; message?: string } | null;
    if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/api/auth")) {
      window.location.assign(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
    }
    throw new ApiError(res.status, body?.code ?? `HTTP_${res.status}`, body?.message ?? "", path);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

/** A stable key for retry-safe commands (onboarding answers, quiz attempts, plan commands). */
export function requestKey(prefix = "web") {
  return `${prefix}_${crypto.randomUUID()}`;
}
