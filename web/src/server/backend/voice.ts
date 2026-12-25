/** Calls to the local voice service (voice_service/server.py). Server-only. */
import { BackendError } from "./client";
import { backendConfig } from "./config";

export async function voice(path: string, contentType: string, body: BodyInit): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(`${backendConfig.voiceUrl}${path}`, {
      method: "POST", headers: { "Content-Type": contentType }, body, cache: "no-store",
      signal: AbortSignal.timeout(90_000),
    });
  } catch (e) {
    const timeout = e instanceof Error && e.name === "TimeoutError";
    throw new BackendError(timeout ? 504 : 503, "VOICE_UNAVAILABLE",
      timeout ? "The voice service took too long." : "Voice is not running. You can still type.", true);
  }
  if (!res.ok) {
    const data = (await res.json().catch(() => null)) as { message?: string } | null;
    throw new BackendError(res.status, "VOICE_FAILED", data?.message ?? "Voice failed.");
  }
  return res;
}
