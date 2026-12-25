/**
 * PDF uploads as background jobs in the web server (D99). POST /api/workbook/documents starts one and returns it at
 * once (202); the browser polls /api/workbook/documents/jobs/{id}. The work is the same two gateway calls the route
 * made before: read the PDF into a note, then (optionally) make flashcards from that note.
 *
 * Jobs live in memory only and are dropped an hour after they finish: they are progress reports, not records (the note
 * and the deck are written by the workbook service as before). A restart of the web server forgets running jobs; the
 * note still appears if the gateway finished it.
 */
import { BackendError } from "./client";
import { wb } from "./workbook";

const READ_MS = 420_000;          // OCR of a long scanned PDF, page by page (same as the old request)
const CARDS_MS = 20 * 60_000;     // card generation retries through model rate limits
const KEEP_MS = 60 * 60_000;      // a finished job is kept this long for the page to collect

export interface PdfResult {
  document_id?: string; note_id: string | null; status: string; pages: number; text_pages: number; ocr_pages: number;
  failed_pages: number; message: string; duplicate?: boolean; deck: { deck_id: string; cards: number } | null;
}

export interface PdfJob {
  id: string;
  filename: string;
  flashcards: boolean;
  status: "running" | "done" | "failed";
  stage: "reading" | "flashcards" | "finished";
  startedAt: string;
  finishedAt?: string;
  result?: PdfResult;
  error?: { status: number; code: string; message: string };
}

interface Entry { sid: string; job: PdfJob }

// Kept on globalThis: route handlers can load this module separately (as in config.ts), and every one must see the
// same jobs.
const shared = globalThis as { buddyPdfJobs?: Map<string, Entry> };
const jobs = (shared.buddyPdfJobs ??= new Map());

function sweep() {
  const cutoff = Date.now() - KEEP_MS;
  for (const [id, e] of jobs) if (e.job.finishedAt && Date.parse(e.job.finishedAt) < cutoff) jobs.delete(id);
}

export function startPdfJob(sid: string, input: { filename: string; bytes: Buffer; folderId?: string; flashcards: boolean; course?: string }): PdfJob {
  sweep();
  const job: PdfJob = {
    id: `pdf_${crypto.randomUUID()}`, filename: input.filename, flashcards: input.flashcards,
    status: "running", stage: "reading", startedAt: new Date().toISOString(),
  };
  jobs.set(job.id, { sid, job });
  void run(sid, job, input);
  return { ...job };
}

async function run(sid: string, job: PdfJob, input: { filename: string; bytes: Buffer; folderId?: string; flashcards: boolean; course?: string }) {
  try {
    const doc = await wb<Omit<PdfResult, "deck">>(sid, "POST", "/documents", {
      filename: input.filename, content_b64: input.bytes.toString("base64"), folder_id: input.folderId,
      course_code: input.course,
    }, undefined, READ_MS);
    if (!doc.note_id) throw new BackendError(422, "UNREADABLE", doc.message || "No text could be read from this PDF.");
    let deck: PdfResult["deck"] = null;
    if (input.flashcards) {
      job.stage = "flashcards";
      deck = await wb<{ deck_id: string; cards: number }>(sid, "POST", `/notes/${encodeURIComponent(doc.note_id)}/flashcards`, {}, undefined, CARDS_MS);
    }
    job.result = { ...doc, deck };
    job.status = "done";
  } catch (e) {
    job.status = "failed";
    job.error = e instanceof BackendError
      ? { status: e.status, code: e.code, message: e.message }
      : { status: 500, code: "INTERNAL_ERROR", message: "The PDF couldn’t be read." };
    if (!(e instanceof BackendError)) console.error("pdf job failed", e);
  } finally {
    job.stage = "finished";
    job.finishedAt = new Date().toISOString();
  }
}

/** One job of this student; another student's job id is "not found", not "forbidden" (no probing). */
export function getPdfJob(sid: string, id: string): PdfJob {
  const e = jobs.get(id);
  if (!e || e.sid !== sid) throw new BackendError(404, "NOT_FOUND", "No such upload.");
  return { ...e.job };
}

/** This student's jobs that are still running or finished in the last hour, newest first. */
export function listPdfJobs(sid: string): PdfJob[] {
  sweep();
  return [...jobs.values()].filter((e) => e.sid === sid).map((e) => ({ ...e.job }))
    .sort((a, b) => b.startedAt.localeCompare(a.startedAt));
}
