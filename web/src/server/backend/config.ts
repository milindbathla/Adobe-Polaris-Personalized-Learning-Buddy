/**
 * Server-only settings for the same-origin backend adapter (BFF). Never import this from a client component:
 * the keys must not reach the browser, which is why nothing here uses the NEXT_PUBLIC_ prefix.
 *
 *   BUDDY_GATEWAY_URL     Agent Gateway (assessment, recommendation, calendar)   default http://127.0.0.1:8100
 *   BUDDY_ORCH_URL        Orchestrator (chat turns, cards, onboarding, memory)    default http://127.0.0.1:8200
 *   BUDDY_GATEWAY_KEY     the gateway's AGENT_API_KEY, when it is set
 *   BUDDY_ORCH_KEY        the orchestrator's service key ORCH_API_KEY (onboarding requires a service key)
 *   BUDDY_AGENT_URL       chat agent (chat turns, cards, transcript; chat_agent_plan.md)  default http://127.0.0.1:8250
 *   BUDDY_AGENT_KEY       the chat agent's service key; default BUDDY_ORCH_KEY (it accepts ORCH_API_KEY)
 *   BUDDY_VOICE_URL       local voice service (voice_service/)                       default http://127.0.0.1:8300
 *   BUDDY_SESSION_SECRET  signs the session cookie; without it a random per-process secret is used (dev only:
 *                         every restart signs everyone out)
 *   BUDDY_BACKEND_TIMEOUT_MS  per-request timeout, default 30000
 */
import { randomBytes } from "node:crypto";

// Kept on globalThis: pages and route handlers load this module separately, and each making its own secret meant a
// page rejected the cookie that log in had just signed (course and quiz pages sent the student back to log in).
const shared = globalThis as { buddyDevSecret?: string };
const devSecret = (shared.buddyDevSecret ??= randomBytes(32).toString("hex"));

export const backendConfig = {
  gatewayUrl: (process.env.BUDDY_GATEWAY_URL ?? "http://127.0.0.1:8100").replace(/\/$/, ""),
  orchUrl: (process.env.BUDDY_ORCH_URL ?? "http://127.0.0.1:8200").replace(/\/$/, ""),
  agentUrl: (process.env.BUDDY_AGENT_URL ?? "http://127.0.0.1:8250").replace(/\/$/, ""),
  voiceUrl: (process.env.BUDDY_VOICE_URL ?? "http://127.0.0.1:8300").replace(/\/$/, ""),
  gatewayKey: process.env.BUDDY_GATEWAY_KEY ?? "",
  orchKey: process.env.BUDDY_ORCH_KEY ?? "",
  agentKey: process.env.BUDDY_AGENT_KEY || process.env.BUDDY_ORCH_KEY || "",
  sessionSecret: process.env.BUDDY_SESSION_SECRET || devSecret,
  timeoutMs: Number(process.env.BUDDY_BACKEND_TIMEOUT_MS ?? 30000),
};
