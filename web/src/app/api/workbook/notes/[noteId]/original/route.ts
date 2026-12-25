import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { id, wb } from "@/server/backend/workbook";

type P = { params: Promise<{ noteId: string }> };

/** The only types served back, so a stored file can never run as a page. Word files are downloaded, not shown. */
const SHOWN = ["application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "video/mp4", "video/quicktime", "video/webm"];
const SAVED: Record<string, string> = { "application/msword": "doc", "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx" };

/** The file a note was made from, for the signed-in student only (the backend checks the note is theirs). */
export async function GET(request: Request, { params }: P) {
  return handle(async () => {
    const sid = await requireStudent();
    const r = await wb<{ content_b64: string; content_type: string }>(sid, "GET", `/notes/${id((await params).noteId, "noteId")}/original`);
    const type = r.content_type;
    if (!SHOWN.includes(type) && !SAVED[type]) throw new BackendError(422, "UNSUPPORTED", "This file can’t be opened.");
    const bytes = Buffer.from(r.content_b64, "base64");
    if (type === "application/pdf" && bytes.subarray(0, 4).toString("latin1") !== "%PDF") throw new BackendError(422, "UNSUPPORTED", "The stored file is not a PDF.");
    const headers: Record<string, string> = {
      "Content-Type": type, "Content-Disposition": SAVED[type] ? `attachment; filename="original.${SAVED[type]}"` : "inline",
      "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Accept-Ranges": "bytes",
    };
    // Safari plays a video only if it can ask for parts of it
    const range = /^bytes=(\d+)-(\d*)$/.exec(request.headers.get("range") ?? "");
    if (range) {
      const from = Number(range[1]);
      const to = Math.min(range[2] ? Number(range[2]) : bytes.length - 1, bytes.length - 1);
      if (from <= to) return new Response(bytes.subarray(from, to + 1), { status: 206, headers: { ...headers, "Content-Range": `bytes ${from}-${to}/${bytes.length}` } });
    }
    return new Response(bytes, { headers });
  });
}
