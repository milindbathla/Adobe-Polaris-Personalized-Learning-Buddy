import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { voice } from "@/server/backend/voice";

const MAX_BYTES = 2_500_000;

/** Speech to text on this machine: takes 16 kHz WAV, returns {text}. The audio is not stored. */
export async function POST(request: Request) {
  return handle(async () => {
    await requireStudent();
    const tooLong = () => new BackendError(413, "TOO_LARGE", "That recording is too long. Keep it under a minute.");
    if (Number(request.headers.get("content-length") ?? 0) > MAX_BYTES) throw tooLong();
    const audio = await request.arrayBuffer();
    if (audio.byteLength > MAX_BYTES) throw tooLong();
    if (!audio.byteLength) throw new BackendError(422, "INVALID_ARGUMENTS", "No audio was recorded.");
    const terms = new URL(request.url).searchParams.get("terms") ?? "";
    const res = await voice(`/transcribe?${new URLSearchParams({ terms: terms.slice(0, 400) })}`, "audio/wav", audio);
    return res.json();
  });
}
