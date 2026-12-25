"use client";

import { LoaderCircle } from "lucide-react";
import { useEffect } from "react";
import { resumeUploadJobs, useUploadJobs } from "@/lib/pdf-jobs";

/** Top-bar chip while PDFs are being read in the background (lib/pdf-jobs.ts). Hidden when nothing is running; the
 *  result itself arrives as a toast. */
export function UploadStatus() {
  const jobs = useUploadJobs();
  useEffect(() => { void resumeUploadJobs(); }, []);
  if (!jobs.length) return <span role="status" aria-live="polite" className="sr-only" />;

  const first = jobs[0];
  const what = first.stage === "flashcards" ? "Making flashcards" : "Reading";
  const label = jobs.length > 1 ? `Reading ${jobs.length} PDFs` : `${what} ${first.filename}`;
  return (
    <span role="status" aria-live="polite" title={jobs.map((j) => j.filename).join(", ")}
      className="flex h-10 max-w-[260px] items-center gap-2 rounded-full bg-fill px-3.5 text-sm font-bold text-ink">
      <LoaderCircle aria-hidden className="size-4 shrink-0 animate-spin" />
      <span className="hidden truncate sm:inline">{label}</span>
      <span className="sr-only sm:hidden">{label}</span>
    </span>
  );
}
