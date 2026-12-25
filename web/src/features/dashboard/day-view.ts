import type { ScheduleView } from "./types";

const clockHour = (h: number) => `${h % 12 || 12} ${h % 24 < 12 ? "am" : "pm"}`;

/**
 * One day, cut from a week view that starts on that day (the backend has no day view).
 * Week positions are percentages of 7 days, so p% is p * 1.68 hours after the day's midnight.
 */
export function dayView(week: ScheduleView, date: Date, now: Date | null): ScheduleView {
  const hours = (p: number) => Math.round(p * 1.68 * 60) / 60;
  const rows = week.groups.map((g) => ({
    ...g,
    rows: g.rows.filter((r) => r.markers.some((m) => hours(m.at) < 24) || (g.key !== "studyPlan" && !!r.bar && hours(r.bar.from) < 24)),
  }));
  const nowHour = now ? now.getHours() + now.getMinutes() / 60 : null;
  // today's class sessions, in hours from midnight
  const sessions = (week.sessions ?? []).map((s) => ({ ...s, from: hours(s.from), to: hours(s.to) })).filter((s) => s.from < 24);
  const times = [...rows.flatMap((g) => g.rows.flatMap((r) => [...r.markers.map((m) => hours(m.at)), ...(r.bar ? [hours(r.bar.from), hours(r.bar.to)] : [])])),
    ...sessions.flatMap((s) => [s.from, s.to])]
    .filter((h) => h > 0 && h < 24);
  // At least ten hours, wide enough for every item and for now.
  const marks = [...times, ...(nowHour === null ? [] : [nowHour])];
  const start = Math.min(14, Math.max(0, Math.floor(Math.min(9, ...marks)) - (marks.length ? 1 : 0)));
  const end = Math.min(24, Math.max(start + 10, Math.ceil(Math.max(...marks, 0)) + 1));
  const x = (h: number) => Math.min(100, Math.max(0, ((h - start) / (end - start)) * 100));
  const day = date.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  const items = rows.reduce((n, g) => n + g.rows.length, 0);
  const classes = week.classes[0] ?? 0;

  return {
    heading: now ? `Today · ${day}` : day,
    range: day,
    summary: `${items} item${items === 1 ? "" : "s"} on ${day}`,
    columns: Array.from({ length: end - start }, (_, i) => ({
      top: "", bottom: clockHour(start + i), current: nowHour !== null && Math.floor(nowHour) === start + i, hatched: false,
    })),
    classTotal: `${classes} session${classes === 1 ? "" : "s"}`,
    classes: [],
    sessions: sessions.map((s) => ({ title: s.title, time: s.time, from: x(s.from), to: Math.max(x(Math.min(s.to, 24)), x(s.from) + 2) })),
    now: { at: x(nowHour ?? 0), label: week.now.label },
    groups: rows.map((g) => ({
      ...g,
      rows: g.rows.map((r) => {
        const repeated = g.key === "studyPlan" && r.markers.length > 1;
        return {
          ...r,
          subtitle: repeated ? `${r.subtitle} this week` : r.subtitle,
          // A repeated block's bar runs across days, so only today's starts are marked.
          bar: r.bar && !repeated
            // At least 2% wide, so a short block stays visible.
            ? { ...r.bar, from: x(hours(r.bar.from)), to: Math.max(x(hours(r.bar.to)), x(hours(r.bar.from)) + 2), clippedStart: hours(r.bar.from) < start, openEnd: hours(r.bar.to) > end }
            : undefined,
          markers: g.key === "studyPlan" && !repeated ? [] : r.markers.filter((m) => hours(m.at) < 24).map((m) => ({ ...m, at: x(hours(m.at)) })),
        };
      }),
    })),
  };
}
