import type { Assignment } from "@/types/core";
import { clock, dayDate, daysFromNow, shortDate } from "../shared/format";

export function statusLabel({ status, grade }: Assignment) {
  if (status === "graded") return grade ? `Graded ${grade}` : "Graded";
  return { notStarted: "Not started", inProgress: "In progress", submitted: "Submitted", late: "Late" }[status];
}

export function dueLine({ dueAt, noDue, submittedAt }: Assignment) {
  if (submittedAt) return `Submitted ${shortDate(submittedAt)}`;
  if (noDue) return "No due date";
  return daysFromNow(dueAt) === 0 ? `Due today, ${clock(dueAt)}` : `Due ${dayDate(dueAt)}`;
}

export const doneCount = (a: Assignment) => a.deliverables.filter((d) => d.done).length;

export const percentDone = (a: Assignment) => (a.deliverables.length ? (doneCount(a) / a.deliverables.length) * 100 : 0);
