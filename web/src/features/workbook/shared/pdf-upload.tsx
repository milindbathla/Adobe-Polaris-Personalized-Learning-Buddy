"use client";

import { FileUp, UploadCloud } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { InlineAlert } from "@/components/ui/alert";
import { toast } from "@/components/ui/toast";
import { ApiError } from "@/lib/api";
import { startPdfUpload } from "@/lib/pdf-jobs";
import { cn } from "@/lib/cn";
import { filesAllowed } from "@/lib/privacy";

export interface PdfResult {
  note_id: string; status: string; pages: number; text_pages: number; ocr_pages: number; failed_pages: number;
  message: string; duplicate?: boolean; deck: { deck_id: string; cards: number } | null;
}

const MAX = 15 * 1024 * 1024;

/** Upload one PDF. The file is handed to a background job (lib/pdf-jobs.ts) and this returns at once: the top
 *  bar shows progress, a toast reports the result, and the page stays usable meanwhile. Pages that could not be
 *  read stay as an inline warning next to where the file was dropped, if that screen is still open. */
function usePdfUpload({ flashcards, folderId, onDone }: { flashcards: boolean; folderId?: string | null; onDone: (r: PdfResult) => void }) {
  const [busy, setBusy] = useState("");
  const [warning, setWarning] = useState<string | null>(null);
  const done = useRef(onDone);
  useEffect(() => { done.current = onDone; });

  async function upload(file: File) {
    setWarning(null);
    if (!filesAllowed()) return;
    if (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf") return toast.error("Only PDF files can be uploaded.");
    if (file.size > MAX) return toast.error("The PDF is larger than 15 MB.");
    setBusy(`Sending ${file.name}…`);
    try {
      await startPdfUpload(file, {
        flashcards, folderId,
        onFinished: (job) => {
          const r = job.result;
          if (!r) return;
          if (r.failed_pages || r.message) setWarning(r.message || `${r.failed_pages} page(s) could not be read.`);
          if (r.note_id) done.current(r as PdfResult);
        },
      });
      toast.info(`${file.name} is being read${flashcards ? " into flashcards" : ""}. Keep working; it’ll show up when it’s ready.`);
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The PDF couldn’t be uploaded.");
    }
    setBusy("");
  }
  return { busy, warning, upload, clearWarning: () => setWarning(null) };
}

function FileInput({ onFile, inputRef }: { onFile: (f: File) => void; inputRef: React.RefObject<HTMLInputElement | null> }) {
  return (
    <input ref={inputRef} type="file" accept="application/pdf,.pdf" className="sr-only" tabIndex={-1} aria-hidden
      onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) onFile(f); }} />
  );
}

/** A compact button (sidebars, toolbars). */
export function PdfUpload({ flashcards = false, folderId, label, className, onDone }: {
  flashcards?: boolean; folderId?: string | null; label: string; className?: string; onDone: (r: PdfResult) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const { busy, upload } = usePdfUpload({ flashcards, folderId, onDone });
  return (
    <>
      <FileInput inputRef={input} onFile={(f) => void upload(f)} />
      <button type="button" disabled={!!busy} onClick={() => filesAllowed() && input.current?.click()}
        title="PDF pages are read by an OCR model through OpenRouter; the file leaves this machine for that."
        className={cn("flex h-9 items-center gap-2 rounded-xl px-3 text-sm font-bold text-sub hover:bg-fill disabled:opacity-60", className)}>
        <FileUp aria-hidden className={cn("size-4", busy && "animate-pulse")} /><span className="truncate">{busy || label}</span>
      </button>
    </>
  );
}

/** A drop zone: drag a PDF onto it, or click (or press Enter) to choose one. */
export function PdfDropZone({ flashcards = false, folderId, title, hint, className, onDone }: {
  flashcards?: boolean; folderId?: string | null; title: string; hint?: string; className?: string; onDone: (r: PdfResult) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const { busy, warning, upload, clearWarning } = usePdfUpload({ flashcards, folderId, onDone });
  return (
    <div className={cn("grid gap-2", className)}>
      <FileInput inputRef={input} onFile={(f) => void upload(f)} />
      <button type="button" disabled={!!busy} onClick={() => filesAllowed() && input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; setOver(true); }}
        onDragEnter={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false); }}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          const f = e.dataTransfer.files?.[0];
          if (f) void upload(f);
        }}
        aria-describedby="pdf-drop-hint"
        className={cn("grid w-full justify-items-center gap-1.5 rounded-2xl border-2 border-dashed px-4 py-6 text-center transition-colors disabled:cursor-wait",
          over ? "border-ink bg-hover" : "border-line-strong bg-surface hover:border-faint hover:bg-fill")}>
        <UploadCloud aria-hidden className={cn("size-7 text-sub", (busy || over) && "animate-bounce")} />
        <span className="text-sm font-bold text-ink">{busy || (over ? "Drop it here" : title)}</span>
        <span id="pdf-drop-hint" className="text-xs text-muted">
          {busy ? "Uploading…" : hint ?? "PDF up to 15 MB · or click to choose a file"}
        </span>
        {busy && <span aria-hidden className="mt-1 block h-1 w-40 overflow-hidden rounded-full bg-hover"><span className="block h-full w-1/3 animate-pulse rounded-full bg-text" /></span>}
      </button>
      {warning && <InlineAlert tone="warning" title="Part of the PDF couldn’t be read" onDismiss={clearWarning}>{warning}. You can type what’s missing into the note.</InlineAlert>}
    </div>
  );
}
