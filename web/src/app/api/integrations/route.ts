import { orchestrator } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";

/** The AI model connection, as the orchestrator reports it. No other service is connected to an account. */
export function GET() {
  return handle(async () => {
    await requireStudent();
    const h = await orchestrator<{ ok?: boolean; llm?: string }>("GET", "/api/health", undefined, { timeoutMs: 10_000 });
    return { ai: h.llm ?? null };
  });
}
