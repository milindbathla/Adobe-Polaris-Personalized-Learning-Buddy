/** What kind of thing a note is, and how the Notes screen words it. */
import { FileText, Image as ImageIcon, NotebookPen, Video, FileType } from "lucide-react";
import type { NoteRow } from "@/server/backend/workbook";

export type Kind = "typed" | "pdf" | "image" | "video" | "word";

export const KINDS: Record<Kind, { label: string; plural: string; Icon: typeof FileText }> = {
  typed: { label: "Typed note", plural: "typed notes", Icon: NotebookPen },
  pdf: { label: "PDF", plural: "PDFs", Icon: FileText },
  image: { label: "Photo", plural: "photos", Icon: ImageIcon },
  video: { label: "Video", plural: "videos", Icon: Video },
  word: { label: "Word document", plural: "Word documents", Icon: FileType },
};

export const kindOf = (fileType: string | null | undefined): Kind =>
  !fileType ? "typed" : fileType === "application/pdf" ? "pdf" : fileType.startsWith("image/") ? "image"
    : fileType.startsWith("video/") ? "video" : "word";

export const sizeOf = (bytes: number) => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

/** A saved summary starts with this line, so its row can say where it came from. */
export const SUMMARY_LINE = "Summarised from ";

export function subOf(n: NoteRow) {
  if (n.preview.startsWith(SUMMARY_LINE)) return n.preview.split("\n")[0];
  const kind = kindOf(n.file_type);
  const detail = kind === "pdf" && n.file_pages ? `${n.file_pages} ${n.file_pages === 1 ? "page" : "pages"}`
    : n.file_size ? sizeOf(n.file_size) : n.course_code;
  return detail ? `${KINDS[kind].label} · ${detail}` : KINDS[kind].label;
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "today, 9:40 am" or "Fri 20 Nov". */
export function dayOf(iso: string, withTime = false) {
  const d = new Date(iso);
  if (d.toDateString() === new Date().toDateString()) {
    return withTime ? `Today, ${d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).toLowerCase()}` : "today";
  }
  return `${DAYS[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** The name suggested for an added file: its own, without the extension and the joining marks. */
export const nameFrom = (filename: string) =>
  filename.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim().replace(/^./, (c) => c.toUpperCase()).slice(0, 120);
