import { BackendError } from "@/server/backend/client";
import { handle } from "@/server/backend/http";
import { requireStudent } from "@/server/backend/session";
import { startPdfJob } from "@/server/backend/pdf-jobs";
import { optId, wb } from "@/server/backend/workbook";

const MAX_BYTES = 15 * 1024 * 1024;

/** The PDFs the student uploaded and how each was read. */
export async function GET() {
  return handle(async () => wb(await requireStudent(), "GET", "/documents"));
}

/** WORK-011: a PDF to a note (OCR through OpenRouter, else text layer). Body: the file itself; query: filename,
 *  folder, course. With ?flashcards=1 the cards are made from the new note too. The work runs as a background job
 *  (server/backend/pdf-jobs.ts): this returns the job at once (202) and the page polls /documents/jobs/{id}. */
export async function POST(request: Request) {
  return handle(async () => {
    const sid = await requireStudent();
    const q = new URL(request.url).searchParams;
    const filename = (q.get("filename") ?? "notes.pdf").replace(/[^\w .()-]/g, "_").slice(0, 120);
    if (!filename.toLowerCase().endsWith(".pdf")) throw new BackendError(415, "UNSUPPORTED", "Only PDF files can be uploaded.");
    const bytes = Buffer.from(await request.arrayBuffer());
    if (!bytes.length) throw new BackendError(422, "INVALID_ARGUMENTS", "The file is empty.");
    if (bytes.length > MAX_BYTES) throw new BackendError(413, "TOO_LARGE", "The PDF is larger than 15 MB.");
    if (bytes.subarray(0, 4).toString("latin1") !== "%PDF") throw new BackendError(415, "UNSUPPORTED", "This file is not a real PDF.");
    const course = q.get("course");
    return startPdfJob(sid, {
      filename, bytes, folderId: optId(q.get("folder"), "folder"), flashcards: q.get("flashcards") === "1",
      course: course && /^[A-Z]{2,5}\d{3}[A-Z]?$/.test(course) ? course : undefined,
    });
  }, 202);
}
