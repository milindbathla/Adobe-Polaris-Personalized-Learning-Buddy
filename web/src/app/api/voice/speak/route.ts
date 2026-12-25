import { handle, readBody, str } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { voice } from "@/server/backend/voice";

/** Text to speech on this machine: returns a WAV file. */
export async function POST(request: Request) {
  return handle(async () => {
    await requireStudent();
    const b = await readBody(request);
    const res = await voice("/speak", "application/json", JSON.stringify({ text: str(b.text, "text", 1500) }));
    return new Response(res.body, { headers: { "Content-Type": "audio/wav", "Cache-Control": "no-store" } });
  });
}
