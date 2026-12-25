/** Fire-and-forget product metrics (see /api/metrics). Never throws and never blocks the screen. */
export type Tracked =
  | { kind: "exposure" | "app_open"; ref?: string }
  | { kind: "rating" | "nps"; value: number; ref?: string }
  | { kind: "mastery"; skill: string; before: number; after: number; ref?: string };

export function track(event: Tracked) {
  void fetch("/api/metrics", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(event), keepalive: true }).catch(() => {});
}

/** One id per browser tab session, so "shown" and "opened" can be matched up. */
export function sessionRef() {
  try {
    let id = sessionStorage.getItem("metrics:session");
    if (!id) { id = Math.random().toString(36).slice(2, 12); sessionStorage.setItem("metrics:session", id); }
    return id;
  } catch { return undefined; }
}
