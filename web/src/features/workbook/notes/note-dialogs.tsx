"use client";

import { Download, ExternalLink, NotebookPen, Pencil, Trash2, UploadCloud, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { Button, buttonClass } from "@/components/ui/button";
import { trap } from "@/components/ui/drawer";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { notify, toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, requestKey } from "@/lib/api";
import { filesAllowed } from "@/lib/privacy";
import type { Folder } from "@/server/backend/workbook";
import { countsChanged } from "../shared/async";
import { Editor, leaveNotes, message, type NoteFull, type OriginalFile } from "./note-editor";
import { cleanTitle, autoTitle } from "./note-title";
import { dayOf, kindOf, KINDS, nameFrom, sizeOf, SUMMARY_LINE } from "./note-files";

const MAX = 15 * 1024 * 1024;
const ACCEPT = "image/png,image/jpeg,image/gif,image/webp,video/mp4,video/quicktime,video/webm,application/pdf,.pdf,.doc,.docx";

/** A box in the middle of the page. Closes on Escape, the cross or the backdrop, if `canClose` agrees. */
function Modal({ label, header, wide, canClose, onClose, children }: {
  label: string; header: React.ReactNode; wide?: boolean; canClose?: () => boolean; onClose: () => void; children: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [opener] = useState(() => (typeof document === "undefined" ? null : (document.activeElement as HTMLElement | null)));
  const close = () => { if (!canClose || canClose()) onClose(); };
  const latest = useRef(close);
  useEffect(() => { latest.current = close; });
  useEffect(() => {
    if (!ref.current?.contains(document.activeElement)) ref.current?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") latest.current(); };
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("keydown", key); opener?.focus(); };
  }, [opener]);
  return createPortal(
    <div className="fixed inset-0 z-40 grid place-items-center bg-black/30 p-4" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label={label} onKeyDown={(e) => trap(e)} style={{ outline: "none" }}
        className={`flex max-h-[90vh] w-full flex-col rounded-2xl border border-line bg-surface shadow-[0_24px_64px_rgba(0,0,0,0.18)] ${wide ? "max-w-[860px]" : "max-w-[520px]"}`}>
        <header className="flex items-center gap-3 border-b border-line px-5 py-3.5">
          {header}
          <button type="button" aria-label="Close" onClick={close} className="grid size-8 shrink-0 place-items-center rounded-full text-sub hover:bg-hover">
            <X aria-hidden className="size-4" />
          </button>
        </header>
        <div className="overflow-y-auto px-5 py-4">{children}</div>
      </div>
    </div>,
    document.body,
  );
}

const Title = ({ title, sub }: { title: string; sub: string }) => (
  <span className="grid min-w-0 flex-1">
    <b className="truncate text-base text-ink">{title}</b>
    <span className="truncate text-[13px] text-muted">{sub}</span>
  </span>
);

export interface AddTarget { folderId: string | null; courseCode?: string }

/** Naming a folder, new or old. Nothing is made or changed until the button is pressed. */
export function NameDialog({ heading, sub, label = "Folder name", initial = "", action, taken, onSave, onClose }: {
  label?: string;
  heading: string;
  sub: string;
  initial?: string;
  action: string;
  taken: (name: string) => boolean;
  onSave: (name: string) => Promise<void>;
  onClose: () => void;
}) {
  const [name, setName] = useState(initial);
  const [busy, setBusy] = useState(false);
  const clean = name.trim();
  const clash = !!clean && clean.toLowerCase() !== initial.toLowerCase() && taken(clean);
  return (
    <Modal label={heading} onClose={onClose} header={<Title title={heading} sub={sub} />}>
      <form className="grid gap-3.5" onSubmit={async (e) => {
        e.preventDefault();
        if (!clean || clash || busy) return;
        setBusy(true);
        await onSave(clean);
      }}>
        <label className="grid gap-1.5 text-[13px] font-bold text-ink">{label}
          <input autoFocus onFocus={(e) => e.target.select()} value={name} maxLength={120} placeholder="For example, Heat transfer"
            aria-invalid={clash || undefined} onChange={(e) => setName(e.target.value)}
            className="h-11 rounded-[10px] border border-line-strong bg-surface px-3.5 text-[15px] font-normal focus:border-accent" />
        </label>
        {clash && <p role="alert" className="text-[13px] text-red">You already have a folder with that name.</p>}
        <div className="flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="accent" disabled={!clean || clash} pending={busy}>{action}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** "Add your notes": a photo, video, PDF or Word file with a name, or a note typed here. With `choices` (from the
 *  header button) the folder is picked here too. */
export function AddNoteDialog({ target, choices, folderName, onClose, onAdded, onWrite }: {
  target: AddTarget;
  choices?: { label: string; value: AddTarget }[];
  folderName: string;
  onClose: () => void;
  onAdded: (folderId: string | null) => void;
  onWrite: (to: AddTarget) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [typed, setTyped] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState(0);
  const [over, setOver] = useState(false);
  const to = choices ? choices[picked]?.value : target;

  function pick(f: File | undefined) {
    if (!f) return;
    setError(null);
    if (f.size > MAX) return setError("The file is larger than 15 MB.");
    if (!/\.(png|jpe?g|gif|webp|mp4|mov|webm|pdf|docx?)$/i.test(f.name)) return setError("Use a photo, a video, a PDF or a Word document.");
    setFile(f);
    if (!typed) setName(nameFrom(f.name));
  }

  async function add() {
    if (!file || !to || busy || !filesAllowed()) return;
    setBusy(true);
    setError(null);
    const title = name.trim() || nameFrom(file.name);
    const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    try {
      const q = new URLSearchParams({ filename: `file${ext}`, title, ...(to.folderId ? { folder: to.folderId } : {}), ...(to.courseCode ? { course: to.courseCode } : {}) });
      const r = await api<{ duplicate?: boolean }>(`/api/workbook/files?${q}`, { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } });
      notify(r.duplicate ? "You have already added this file." : `${title} added.`, "success");
      countsChanged();
      onAdded(to.folderId);
    } catch (e) {
      setError(message(e, "The file couldn’t be added."));
      setBusy(false);
    }
  }

  return (
    <Modal label="Add a note" onClose={onClose} header={<Title title="Add your notes" sub={choices ? "Pick the folder they go in" : `to ${folderName}`} />}>
      <div className="grid gap-3.5">
        {choices && (choices.length ? (
          <label className="grid gap-1 text-[13px] font-bold text-ink">Folder
            <select value={picked} onChange={(e) => setPicked(Number(e.target.value))} className="h-10 rounded-[10px] border border-line-strong bg-surface px-2.5 text-sm font-normal">
              {choices.map((c, i) => <option key={c.label} value={i}>{c.label}</option>)}
            </select>
          </label>
        ) : <p className="text-sm text-sub">You have no skill folders yet. Use “Add folder” under Skills first.</p>)}
        <label onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); pick(e.dataTransfer.files?.[0]); }}
          className={`grid cursor-pointer justify-items-center gap-1 rounded-2xl border-2 border-dashed px-4 py-6 text-center has-focus-visible:border-accent ${over ? "border-ink bg-hover" : "border-line-strong hover:bg-fill"}`}>
          <UploadCloud aria-hidden className="size-7 text-sub" />
          <b className="text-sm text-ink">{file ? "Choose a different file" : "Choose a file to upload"}</b>
          <span className="text-xs text-muted">Photo, video, PDF or Word document, up to 15 MB</span>
          <input type="file" accept={ACCEPT} className="sr-only" aria-label="Upload a file" onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
        {file && <p className="truncate rounded-xl bg-page px-3 py-2 text-[13px] text-sub">{file.name} · {sizeOf(file.size)}</p>}
        {file?.name.toLowerCase().endsWith(".pdf") && <p className="text-xs text-muted">PDF pages may be read by an OCR model through OpenRouter; the file leaves this machine for that.</p>}
        <label className="grid gap-1 text-[13px] font-bold text-ink">Name
          <input value={name} maxLength={120} onChange={(e) => { setName(e.target.value); setTyped(true); }} placeholder="Upload a file to get a suggested name"
            className="h-10 rounded-[10px] border border-line-strong bg-surface px-3 text-sm font-normal" />
        </label>
        {error && <p role="alert" className="text-[13px] text-red">{error}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" disabled={!to} onClick={() => to && onWrite(to)} className={buttonClass({ variant: "ghost", size: "md", className: "pl-2!" })}>
            <NotebookPen aria-hidden className="size-4" />Write a note instead
          </button>
          <Button variant="secondary" className="ml-auto" onClick={onClose}>Cancel</Button>
          <Button variant="accent" disabled={!file || !to} pending={busy} onClick={() => void add()}>Add note</Button>
        </div>
      </div>
    </Modal>
  );
}

/** A note opened: the file or its text, with "Edit and flashcards" switching to the editor. `noteId` null is a new
 *  typed note. */
export function NoteDialog({ noteId, folders, target, onChanged, onDelete, onClose }: {
  noteId: string | null;
  folders: Folder[];
  target: AddTarget;
  onChanged: (id: string | null) => void;
  /** Asks, then deletes this note; resolves to whether it did. */
  onDelete: () => Promise<boolean>;
  onClose: () => void;
}) {
  const [editing, setEditing] = useState(!noteId);
  const loaded = useApi<{ note: NoteFull & { updated_at: string; created_at: string }; original: OriginalFile | null }>(noteId ? `/api/workbook/notes/${encodeURIComponent(noteId)}` : null);
  const note = loaded.data?.note;
  const original = loaded.data?.original ?? null;
  const ext = original?.filename.split(".").pop()?.toLowerCase() ?? "";
  const kind = kindOf(!original ? null : ext === "pdf" ? "application/pdf" : /^(png|jpe?g|gif|webp)$/.test(ext) ? "image/" : /^(mp4|mov|webm)$/.test(ext) ? "video/" : "word");
  const url = `/api/workbook/notes/${encodeURIComponent(noteId ?? "")}/original`;
  const title = note ? autoTitle(note.title, note.body) ?? cleanTitle(note.title) : noteId ? "Note" : "New note";
  const folder = folders.find((f) => f.folder_id === note?.folder_id)?.name;
  const meta = note ? [KINDS[kind].label, original && sizeOf(original.byte_size), `Added ${dayOf(note.created_at, true)}`, folder].filter(Boolean).join(" · ") : "Typed note";

  return (
    <Modal label={editing ? "Edit note" : "Note preview"} wide canClose={leaveNotes} onClose={onClose}
      header={
        <>
          <Title title={title} sub={meta} />
          {original && kind !== "word" && (
            <a href={url} target="_blank" rel="noopener noreferrer" className="flex items-center gap-1.5 text-[13px] font-bold text-sub hover:text-ink">
              <ExternalLink aria-hidden className="size-4" />Open in new tab
            </a>
          )}
        </>
      }>
      {editing ? (
        <Editor noteId={noteId} folders={folders} defaultFolder={target.folderId} defaultCourse={target.courseCode}
          onSaved={(id) => { onChanged(id); loaded.retry(); }} onRemoved={() => { onChanged(null); onClose(); }} />
      ) : loaded.error ? <ErrorState message={loaded.error} onRetry={loaded.retry} /> : !note ? <LoadingState label="Opening the note" variant="detail" /> : (
        <div className="grid gap-3">
          {kind === "pdf" && <iframe title={title} src={url} className="h-[60vh] w-full rounded-xl border border-line bg-page" />}
          {/* eslint-disable-next-line @next/next/no-img-element -- the student's own file, served with no-store */}
          {kind === "image" && <img src={url} alt={title} className="mx-auto max-h-[60vh] max-w-full rounded-xl" />}
          {kind === "video" && <video src={url} controls className="max-h-[60vh] w-full rounded-xl bg-black" />}
          {kind === "word" && (
            <a href={url} className="flex w-fit items-center gap-1.5 text-sm font-bold text-accent"><Download aria-hidden className="size-4" />Download the Word file</a>
          )}
          {(kind === "typed" || kind === "word") && (
            <div className="max-h-[56vh] overflow-y-auto rounded-xl bg-page p-4 text-sm leading-relaxed whitespace-pre-wrap wrap-anywhere text-text">
              {note.body.trim() || "This note has no text yet."}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => setEditing(true)}><Pencil aria-hidden className="size-4" />Edit and flashcards</Button>
            <Button variant="ghost" className="ml-auto text-red!" onClick={async () => { if (await onDelete()) onClose(); }}><Trash2 aria-hidden className="size-4" />Delete note</Button>
          </div>
        </div>
      )}
    </Modal>
  );
}

export interface Summary { items: { note_id: string; title: string; points: string[] }[]; skipped: string[] }

const escape = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** Buddy's summary of the chosen notes: save it as a note in the folder, or download it as a Word file. */
export function SummaryDialog({ summary, folderName, target, onSaved, onClose }: {
  summary: Summary; folderName: string; target: AddTarget; onSaved: () => void; onClose: () => void;
}) {
  const [saving, setSaving] = useState(false);
  const [key] = useState(() => requestKey("summary"));
  const n = summary.items.length;
  const count = `${n} ${n === 1 ? "note" : "notes"}`;
  const file = `Summary - ${folderName}.doc`;

  async function save() {
    setSaving(true);
    const body = [`${SUMMARY_LINE}${summary.items.map((i) => i.title).join(", ")}`,
      ...summary.items.map((i) => `${i.title}\n${i.points.map((p) => `- ${p}`).join("\n")}`)].join("\n\n");
    try {
      await api("/api/workbook/notes", { method: "POST", body: JSON.stringify({ title: `Summary of ${count}`, body, folderId: target.folderId ?? undefined, courseCode: target.courseCode, requestKey: key }) });
      countsChanged();
      notify("Summary saved to this folder.", "success");
      onSaved();
    } catch (e) {
      toast.error(message(e, "The summary couldn’t be saved."));
      setSaving(false);
    }
  }

  function download() {
    const html = `<html><head><meta charset="utf-8"></head><body><h1>Summary: ${escape(folderName)}</h1>${summary.items.map((i) => `<h2>${escape(i.title)}</h2><ul>${i.points.map((p) => `<li>${escape(p)}</li>`).join("")}</ul>`).join("")}</body></html>`;
    const url = URL.createObjectURL(new Blob([html], { type: "application/msword" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = file;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <Modal label="Summary preview" wide onClose={onClose}
      header={
        <>
          <Title title={file} sub={`Word document · Summary of ${count}`} />
          <Button variant="accent" size="sm" pending={saving} onClick={() => void save()}>Save summary</Button>
          <Button variant="secondary" size="sm" onClick={download}><Download aria-hidden className="size-4" />Download</Button>
        </>
      }>
      <div className="grid gap-4">
        <div>
          <h3 className="text-lg font-extrabold text-ink">Summary: {folderName}</h3>
          <p className="flex items-center gap-1.5 text-[13px] text-muted"><BuddyMark aria-hidden className="size-3.5" />{count} summarised by Polaris. Check it against your notes: it can get details wrong.</p>
        </div>
        {summary.items.map((i) => (
          <section key={i.note_id} className="grid gap-1.5">
            <h4 className="text-sm font-extrabold text-ink">{i.title}</h4>
            <ul className="list-disc pl-5 text-sm leading-relaxed text-text">{i.points.map((p) => <li key={p}>{p}</li>)}</ul>
          </section>
        ))}
        {summary.skipped.length > 0 && <p className="text-[13px] text-muted">Left out, no text to read: {summary.skipped.join(", ")}.</p>}
      </div>
    </Modal>
  );
}
