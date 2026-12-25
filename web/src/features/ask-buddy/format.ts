const DAY = 86_400_000;

export type Group = "Today" | "Yesterday" | "Previous 7 days" | "Earlier";
export const GROUPS: Group[] = ["Today", "Yesterday", "Previous 7 days", "Earlier"];

export function groupOf(ts: number, now: number): Group {
  const today = new Date(now).setHours(0, 0, 0, 0);
  if (ts >= today) return "Today";
  if (ts >= today - DAY) return "Yesterday";
  if (ts >= today - 7 * DAY) return "Previous 7 days";
  return "Earlier";
}

/** "9:12 pm" today, "Yesterday", "Sun" within the week, "18 Nov" before that. */
export function whenLabel(ts: number, now: number): string {
  const g = groupOf(ts, now);
  const d = new Date(ts);
  if (g === "Today") return d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).toLowerCase();
  if (g === "Yesterday") return "Yesterday";
  if (g === "Previous 7 days") return d.toLocaleDateString("en-GB", { weekday: "short" });
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export const countLabel = (n: number) => `${n} ${n === 1 ? "message" : "messages"}`;
