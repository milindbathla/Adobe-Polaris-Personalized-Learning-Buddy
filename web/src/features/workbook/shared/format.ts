import { DEMO_NOW } from "@/lib/constants";

export const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
export const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function daysFromNow(iso: string) {
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((midnight(new Date(iso)) - midnight(DEMO_NOW)) / 86_400_000);
}

export function shortDate(iso: string) {
  const d = new Date(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

export function dayDate(iso: string) {
  return `${WEEKDAYS[new Date(iso).getDay()]} ${shortDate(iso)}`;
}

export function clock(iso: string) {
  const d = new Date(iso);
  const minutes = String(d.getMinutes()).padStart(2, "0");
  return `${d.getHours() % 12 || 12}:${minutes} ${d.getHours() < 12 ? "am" : "pm"}`;
}

/** "Today", "Tomorrow" or the weekday, then the time without ":00". */
export function planWhen(iso: string, separator: string) {
  const days = daysFromNow(iso);
  const day = days === 0 ? "Today" : days === 1 ? "Tomorrow" : WEEKDAYS[new Date(iso).getDay()];
  return `${day}${separator}${clock(iso).replace(":00", "")}`;
}
