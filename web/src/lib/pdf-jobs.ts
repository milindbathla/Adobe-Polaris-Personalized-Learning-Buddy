"use client";

/**
 * PDF uploads from the browser (D99). The server reads the PDF in a background job (server/backend/pdf-jobs.ts);
 * this starts the job, polls it, reports the result with a toast and keeps a small list the top bar shows
 * (components/shell/upload-status.tsx), so the page stays usable while a long scan is read.
 */
import { useSyncExternalStore } from "react";
import { notify, toast } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";

export interface PdfJobResult {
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
  result?: PdfJobResult;
  error?: { status: number; code: string; message: string };
}

const POLL_MS = 2_000;
const GIVE_UP_MS = 25 * 60_000;   // longer than the server's read + card timeouts together

// ---- the list the top bar shows --------------------------------------------------------------------------------
let active: PdfJob[] = [];
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

function put(job: PdfJob) {
  active = job.status === "running"
    ? [...active.filter((j) => j.id !== job.id), job]
    : active.filter((j) => j.id !== job.id);
  emit();
}

const EMPTY: PdfJob[] = [];
export function useUploadJobs(): PdfJob[] {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => active,
    () => EMPTY,
  );
}

// ---- polling ---------------------------------------------------------------------------------------------------
const watching = new Map<string, Promise<PdfJob>>();
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Polls one job until it finishes. Network hiccups are retried; a 404 (server restarted) ends it as failed. */
function watch(job: PdfJob): Promise<PdfJob> {
  const known = watching.get(job.id);
  if (known) return known;
  const p = (async () => {
    put(job);
    const until = Date.now() + GIVE_UP_MS;
    let current = job;
    while (current.status === "running" && Date.now() < until) {
      await sleep(POLL_MS);
      try {
        current = await api<PdfJob>(`/api/workbook/documents/jobs/${encodeURIComponent(job.id)}`);
        put(current);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) {
          current = { ...current, status: "failed", error: { status: 404, code: "NOT_FOUND", message: "The upload was lost when the server restarted. Check your notes, then try again." } };
        }
      }
    }
    if (current.status === "running") {
      current = { ...current, status: "failed", error: { status: 504, code: "TIMEOUT", message: "Reading the PDF is taking too long. Check your notes later." } };
    }
    put(current);
    watching.delete(job.id);
    // the notes, decks and anything else that lists them reload (useApi listens for this)
    if (current.status === "done") window.dispatchEvent(new Event("buddy:changed"));
    return current;
  })();
  watching.set(job.id, p);
  return p;
}

async function start(file: File, opts: { flashcards?: boolean; folderId?: string | null; course?: string }) {
  const q = new URLSearchParams({ filename: file.name });
  if (opts.flashcards) q.set("flashcards", "1");
  if (opts.folderId) q.set("folder", opts.folderId);
  if (opts.course) q.set("course", opts.course);
  return api<PdfJob>(`/api/workbook/documents?${q}`, { method: "POST", body: file, headers: { "Content-Type": "application/pdf" } });
}

/** Starts an upload and returns as soon as the server has the file. The result arrives later: a toast reports it and
 *  `onFinished` gets the finished job (done or failed). Throws ApiError when the server refuses the file. */
export async function startPdfUpload(file: File, opts: {
  flashcards?: boolean; folderId?: string | null; course?: string; onFinished?: (job: PdfJob) => void;
} = {}): Promise<PdfJob> {
  const job = await start(file, opts);
  void watch(job).then((done) => {
    if (done.status === "done") {
      const r = done.result;
      const cards = r?.deck ? ` · ${r.deck.cards} flashcards made` : "";
      notify(r?.duplicate ? `${done.filename} was already uploaded${cards}` : `${done.filename} is ready${cards}`, "success");
    } else {
      toast.error(done.error?.message || `${done.filename} couldn’t be read.`);
    }
    opts.onFinished?.(done);
  });
  return job;
}

/** Uploads a PDF and waits for its note (chat attachments need the note id before the question is sent). The top bar
 *  still shows progress. Throws ApiError when the file is refused or could not be read. */
export async function uploadPdfAndWait(file: File): Promise<PdfJobResult & { note_id: string }> {
  const done = await watch(await start(file, {}));
  if (done.status !== "done" || !done.result?.note_id) {
    const err = done.error ?? { status: 422, code: "UNREADABLE", message: "No text could be read from this PDF." };
    throw new ApiError(err.status, err.code, err.message, "/api/workbook/documents");
  }
  return done.result as PdfJobResult & { note_id: string };
}

/** Picks up jobs still running on the server (after a page reload), so the top bar keeps showing them. */
export async function resumeUploadJobs() {
  try {
    const { jobs } = await api<{ jobs: PdfJob[] }>("/api/workbook/documents/jobs");
    for (const j of jobs) if (j.status === "running") void watch(j);
  } catch {
    // not signed in yet, or the server is down: nothing to resume
  }
}
