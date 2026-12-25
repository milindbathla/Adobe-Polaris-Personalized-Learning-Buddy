"use client";

import { ExternalLink, Layers, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { InlineAlert } from "@/components/ui/alert";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { Button } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { notify, toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import type { Folder } from "@/server/backend/workbook";
import { countsChanged } from "../shared/async";
import { autoTitle, cleanTitle } from "./note-title";

export interface NoteFull { note_id: string; folder_id: string | null; title: string; body: string; course_code: string | null; version: number }
export interface OriginalFile { document_id: string; filename: string; byte_size: number }
interface DeckRow { deck_id: string; title: string; cards: number }

export const message = (e: unknown, fallback: string) => (e instanceof ApiError && e.detail ? e.detail : fallback);

/** Set while the open note has unsaved edits; anything that would drop them asks first. */
let unsaved = false;
export function leaveNotes() {
  // the flag is cleared by the editor when it closes or saves: after OK it may stay open (e.g. "Add notes" again)
  return !unsaved || window.confirm("This note has unsaved changes. Leave without saving?");
}

/** WORK-004..010: one note's text, folder and course, and the flashcards made from it. */
export function Editor({ noteId, folders, defaultFolder, defaultCourse, onSaved, onRemoved }: {
  noteId: string | null;
  folders: Folder[];
  defaultFolder: string | null;
  defaultCourse?: string;
  onSaved: (id: string) => void;
  onRemoved: () => void;
}) {
  const loaded = useApi<{ note: NoteFull; decks: DeckRow[]; original: OriginalFile | null }>(noteId ? `/api/workbook/notes/${encodeURIComponent(noteId)}` : null);
  const note = loaded.data?.note;
  const [title, setTitle] = useState<string | null>(null);
  const [body, setBody] = useState<string | null>(null);
  const [course, setCourse] = useState<string | null>(null);
  const [folderId, setFolderId] = useState<string | null | undefined>(undefined);
  const [saving, setSaving] = useState(false);
  const [making, setMaking] = useState(false);
  const [card, setCard] = useState({ q: "", a: "" });
  const [key] = useState(() => requestKey("note"));
  const [conflict, setConflict] = useState(false);
  const [adding, setAdding] = useState(false);
  const titled = useRef(false);

  // A note whose title is generic (scan, IMG_0012…) gets a title from its text once; a title the student wrote or edited is never touched.
  useEffect(() => {
    if (!noteId || !note || titled.current || title !== null) return;
    titled.current = true;
    const next = autoTitle(note.title, note.body);
    if (!next) return;
    api(`/api/workbook/notes/${encodeURIComponent(noteId)}`, { method: "PUT", body: JSON.stringify({ title: next, body: note.body, folderId: note.folder_id || undefined, courseCode: note.course_code || undefined, expectedVersion: note.version }) })
      .then(() => { onSaved(noteId); }).catch(() => {});
  }, [noteId, note, title, onSaved]);

  const edited = title !== null || body !== null || course !== null || folderId !== undefined;
  useEffect(() => {
    if (!edited) return;
    unsaved = true;
    const unload = (e: BeforeUnloadEvent) => e.preventDefault();
    // links elsewhere in the app (such as the sidebar) do not unload the page, so they are asked about here
    const link = (e: MouseEvent) => {
      const a = (e.target as Element).closest?.("a[href]");
      if (a && a.getAttribute("target") !== "_blank" && !leaveNotes()) { e.preventDefault(); e.stopPropagation(); }
    };
    window.addEventListener("beforeunload", unload);
    document.addEventListener("click", link, true);
    return () => {
      unsaved = false;
      window.removeEventListener("beforeunload", unload);
      document.removeEventListener("click", link, true);
    };
  }, [edited]);

  if (noteId && loaded.error) return <ErrorState message={loaded.error} onRetry={loaded.retry} />;
  if (noteId && !note) return <LoadingState label="Opening the note" variant="detail" />;

  const t = title ?? (note ? autoTitle(note.title, note.body) ?? cleanTitle(note.title) : "");
  const b = body ?? note?.body ?? "";
  const c = course ?? note?.course_code ?? (noteId ? "" : defaultCourse ?? "");
  const f = folderId === undefined ? note?.folder_id ?? defaultFolder : folderId;
  // only a PDF is shown beside its text; photos, videos and Word files are shown by the preview
  const original = loaded.data?.original?.filename.toLowerCase().endsWith(".pdf") ? loaded.data.original : null;
  const originalUrl = `/api/workbook/notes/${encodeURIComponent(noteId ?? "")}/original`;
  const dirty = title !== null || body !== null || course !== null || folderId !== undefined;

  async function save(over: { folder?: string | null } = {}) {
    if (!t.trim()) return notify("Give the note a title.");
    setSaving(true);
    try {
      // a folder picked from the list saves at once, before its state update has landed
      const fo = over.folder !== undefined ? over.folder : f;
      const payload = { title: t, body: b, folderId: fo || undefined, courseCode: c.trim().toUpperCase() || undefined };
      const r = noteId
        ? await api<{ note_id: string; version: number }>(`/api/workbook/notes/${encodeURIComponent(noteId)}`, { method: "PUT", body: JSON.stringify({ ...payload, expectedVersion: note?.version }) })
        : await api<{ note_id: string; version: number }>("/api/workbook/notes", { method: "POST", body: JSON.stringify({ ...payload, requestKey: key }) });
      toast.success("Note saved.");
      // take the saved version as the loaded one, so the editor is clean again (typing done meanwhile is kept)
      if (noteId && loaded.data && note) {
        loaded.setData({ ...loaded.data, note: { ...note, title: t, body: b, course_code: payload.courseCode ?? null, folder_id: payload.folderId ?? null, version: r.version } });
        setTitle((v) => (v === title ? null : v));
        setBody((v) => (v === body ? null : v));
        setCourse((v) => (v === course ? null : v));
        setFolderId((v) => (v === folderId ? undefined : v));
      }
      countsChanged();
      unsaved = false;
      onSaved(r.note_id);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(true);
      else toast.error(message(e, "The note couldn’t be saved."));
    }
    setSaving(false);
  }

  async function remove() {
    if (!noteId || !window.confirm("Remove this note?")) return;
    try {
      await api(`/api/workbook/notes/${encodeURIComponent(noteId)}`, { method: "DELETE" });
      countsChanged();
      unsaved = false;
      onRemoved();
    } catch (e) {
      toast.error(message(e, "The note couldn’t be removed."));
    }
  }

  async function makeCards() {
    if (!noteId) return;
    if (dirty) return notify("Save the note first.");
    setMaking(true);
    try {
      const r = await api<{ cards: number }>(`/api/workbook/notes/${encodeURIComponent(noteId)}/flashcards`, { method: "POST" });
      countsChanged();
      toast.success(`${r.cards} flashcards made. Check them in the Flashcards tab: the model can get details wrong.`);
      loaded.retry();
    } catch (e) {
      toast.error(message(e, "Flashcards couldn’t be made just now."));
    }
    setMaking(false);
  }

  async function addCard() {
    if (!noteId || adding || !card.q.trim() || !card.a.trim()) return;
    setAdding(true);
    try {
      await api("/api/workbook/flashcards", { method: "POST", body: JSON.stringify({ question: card.q, answer: card.a, noteId }) });
      setCard({ q: "", a: "" });
      toast.success("Card added.");
      countsChanged();
      loaded.retry();
    } catch (e) {
      toast.error(message(e, "The card couldn’t be added."));
    }
    setAdding(false);
  }

  return (
    <div className="grid gap-3">
      {conflict && (
        <InlineAlert tone="warning" title="This note changed somewhere else"
          action={<Button size="sm" variant="secondary" onClick={() => { setConflict(false); setTitle(null); setBody(null); setCourse(null); setFolderId(undefined); loaded.retry(); }}>Reload the latest</Button>}>
          It was saved in another tab or by Polaris after you opened it. Reload to see that version; copy anything you want to keep first.
        </InlineAlert>
      )}
      <div className="flex items-start gap-2">
        <input autoFocus={!noteId} aria-label="Title" value={t} onChange={(e) => setTitle(e.target.value)} maxLength={200} placeholder="Title"
          className="min-w-0 flex-1 bg-transparent text-xl font-bold text-ink outline-none placeholder:text-muted" />
      </div>
      <div className="flex flex-wrap gap-2">
        <label className="flex max-w-full min-w-0 items-center gap-1.5 text-xs text-muted">Folder
          <select value={f ?? ""} onChange={(e) => { const v = e.target.value || null; setFolderId(v); if (noteId) void save({ folder: v }); }} className="h-8 max-w-56 min-w-0 rounded-lg border border-line bg-surface px-2 text-xs text-ink">
            <option value="">None</option>
            {folders.map((x) => <option key={x.folder_id} value={x.folder_id}>{x.name}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1.5 text-xs text-muted">Course
          <input value={c} onChange={(e) => setCourse(e.target.value)} maxLength={10}
            onBlur={() => {
              // to-do board: changing the folder or typing a course "did nothing" until Save; both now save at once
              if (!noteId || course === null || course.trim().toUpperCase() === (note?.course_code ?? "")) return;
              // the API drops a code it cannot read, so say so instead of clearing it silently
              if (course.trim() && !/^[A-Z]{2,5}\d{3}[A-Z]?$/.test(course.trim().toUpperCase())) return notify("Use a course code like CHE311.");
              void save();
            }}
            onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} placeholder="e.g. CHE311"
            className="h-8 w-28 rounded-lg border border-line bg-surface px-2 text-xs text-ink uppercase" />
        </label>
      </div>
      {original && (
        <div className="flex flex-wrap items-center gap-2">
          <a href={originalUrl} target="_blank" rel="noopener noreferrer" className="ml-auto flex items-center gap-1.5 text-sm font-bold text-sub hover:text-ink">
            <ExternalLink aria-hidden className="size-4" />Open in new tab
          </a>
        </div>
      )}
      {original ? (
        <>
          <iframe title="Original PDF" src={originalUrl} className="h-[52vh] w-full min-w-0 rounded-xl border border-line bg-page" />
          <details>
            <summary className="cursor-pointer text-sm font-bold text-sub">Text read from this PDF</summary>
            <textarea aria-label="Note" value={b} onChange={(e) => setBody(e.target.value)} rows={12} maxLength={100000}
              className="mt-2 w-full resize-y rounded-xl border border-line bg-page p-3 text-sm leading-relaxed outline-none focus:border-faint" />
          </details>
        </>
      ) : <textarea aria-label="Note" value={b} onChange={(e) => setBody(e.target.value)} rows={16} maxLength={100000}
        placeholder="Write your note…" className="min-h-64 resize-y rounded-xl border border-line bg-page p-3 text-sm leading-relaxed outline-none focus:border-faint" />}
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={saving || (!dirty && !!noteId)} onClick={() => void save()}>{saving ? "Saving…" : "Save"}</Button>
        {noteId && (
          <>
            <Button variant="secondary" disabled={making} onClick={() => void makeCards()}>
              <BuddyMark aria-hidden className="size-4" />{making ? "Making cards…" : "Make flashcards"}
            </Button>
            <Button variant="secondary" className="ml-auto" onClick={() => void remove()}><Trash2 aria-hidden className="size-4" />Remove</Button>
          </>
        )}
      </div>
      {noteId && (
        <div className="grid gap-2 border-t border-line pt-3">
          <h3 className="flex items-center gap-2 text-sm font-bold text-ink"><Layers aria-hidden className="size-4" />Flashcards from this note</h3>
          {loaded.data?.decks.length ? (
            <ul className="flex flex-wrap gap-2">
              {loaded.data.decks.map((d) => <li key={d.deck_id} className="rounded-full bg-fill px-3 py-1 text-xs font-bold text-sub">{cleanTitle(d.title)} · {d.cards} cards</li>)}
            </ul>
          ) : <p className="text-xs text-muted">None yet. Make them from the note, or add one by hand.</p>}
          <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto]">
            <input aria-label="Card question" value={card.q} onChange={(e) => setCard({ ...card, q: e.target.value })} maxLength={2000} placeholder="Question"
              className="h-9 rounded-lg border border-line bg-surface px-2.5 text-sm" />
            <input aria-label="Card answer" value={card.a} onChange={(e) => setCard({ ...card, a: e.target.value })} maxLength={4000} placeholder="Answer"
              className="h-9 rounded-lg border border-line bg-surface px-2.5 text-sm" />
            <Button size="sm" variant="secondary" disabled={adding || !card.q.trim() || !card.a.trim()} onClick={() => void addCard()}>Add card</Button>
          </div>
        </div>
      )}
    </div>
  );
}
