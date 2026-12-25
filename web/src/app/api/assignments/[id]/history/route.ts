import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

interface Audit { actor: string; command: string; diff: { after?: Record<string, unknown> }; at: string }

/** WORK-017: the assignment's history: every change, who made it and when, newest first. */
export async function GET(_: Request, { params }: { params: Promise<{ id: string }> }) {
  return handle(async () => {
    const r = await wb<{ audit: Audit[] }>(await requireStudent(), "GET", `/assignments/${id((await params).id, "id")}/history`);
    const who = (a: string) => (a === "agent" ? "Polaris" : a === "admin" ? "Admin" : "You");
    const what = (a: Audit) => {
      const after = a.diff?.after ?? {};
      if (a.command.endsWith(".status")) return `Status set to ${String(after.status ?? "").replace("_", " ")}${after.score != null ? ` (${Math.round(Number(after.score) * 100)}%)` : ""}`;
      if (a.command.endsWith(".delete")) return "Removed";
      return "Saved";
    };
    return { history: r.audit.map((a) => ({ at: a.at, by: who(a.actor), what: what(a) })) };
  });
}
