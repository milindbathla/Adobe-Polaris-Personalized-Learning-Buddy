import { notify, toast } from "@/components/ui/toast";
import { uploadPdfAndWait } from "@/lib/pdf-jobs";
import { filesAllowed } from "@/lib/privacy";
import type { Attachment } from "@/lib/buddy";

const MAX_BYTES = 15 * 1024 * 1024;
const TEXT_FILE = /\.(txt|md|csv)$/i;

/** Checks a picked file; returns it when Buddy can read it, otherwise says why and returns null. */
export function acceptFile(f: File | undefined): File | null {
  if (!f || !filesAllowed()) return null;
  if (!/\.pdf$/i.test(f.name) && !TEXT_FILE.test(f.name)) {
    notify("Attach a PDF or a text file (.txt, .md, .csv).");
    return null;
  }
  if (f.size > MAX_BYTES) {
    toast.error("The file is larger than 15 MB.");
    return null;
  }
  return f;
}

/** Same as the dashboard's Ask box: a PDF is stored and read into a note first (OCR, else text layer);
 *  a plain-text file is read here. Either way Buddy gets the text with the question. */
export async function attach(file: File): Promise<Attachment> {
  if (TEXT_FILE.test(file.name)) return { name: file.name, text: await file.text() };
  const r = await uploadPdfAndWait(file);
  return { name: file.name, noteId: r.note_id };
}
