"use client";

import { ToggleLabel } from "@/components/ui/toggle-label";
import { ArrowDown, ArrowUp, Check, Ellipsis, GraduationCap, Lightbulb, Palette, Pencil, Plus, Search, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { Button, buttonClass } from "@/components/ui/button";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { notify, toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, requestKey } from "@/lib/api";
import { cn } from "@/lib/cn";
import { HeaderTools } from "../shared/header-tools";
import { ROUTES } from "@/lib/constants";
import type { Folder, NoteRow } from "@/server/backend/workbook";
import { countsChanged } from "../shared/async";
import { CountPill, Panel, StackCard, tintOf } from "../shared/ui";
import type { TabViewProps } from "../workbook";
import { AddNoteDialog, NameDialog, NoteDialog, SummaryDialog, type AddTarget, type Summary } from "./note-dialogs";
import { message } from "./note-editor";
import { dayOf, kindOf, KINDS, subOf, type Kind } from "./note-files";
import { autoTitle, cleanTitle } from "./note-title";

export { leaveNotes } from "./note-editor";

type Section = "course" | "skill";
const SECTIONS: { id: Section; title: string }[] = [{ id: "course", title: "Courses" }, { id: "skill", title: "Skills" }];
const COLOURS: Record<string, string> = { indigo: "#7479dd", seafoam: "#5cc8c2", orange: "#f2a35c", violet: "#ae84e6", pink: "#e487ae", teal: "#3fa89b", graphite: "#6b7a90" };
const DEFAULTS: Record<Section, string[]> = { course: ["indigo", "seafoam", "orange", "violet", "pink", "graphite"], skill: ["teal", "indigo", "orange", "pink"] };
/** How many notes one summary, and one quiz, can take. */
const SUMMARY_NOTES = 10;
const QUIZ_NOTES = 30;
const QUIZ_BUTTON = "flex h-11 flex-1 items-center justify-center gap-2 rounded-full border border-line-strong bg-surface px-4 text-sm font-bold whitespace-nowrap text-text hover:bg-fill disabled:opacity-40";
/** Notes outside any folder (including those of a deleted folder). */
const UNFILED = "none";

const sectionOf = (f: Folder): Section => f.extra?.kind ?? "course";
const titleOf = (n: NoteRow) => autoTitle(n.title, n.preview) ?? cleanTitle(n.title);

/** The header's "Add notes": for a course or for a skill. */
export function AddNotesButton({ onPick }: { onPick: (kind: Section) => void }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  return (
    <div className="relative" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOpen(false); }}
      onKeyDown={(e) => { if (e.key === "Escape") { trigger.current?.focus(); setOpen(false); } }}>
      <button ref={trigger} type="button" aria-haspopup="true" aria-expanded={open} onClick={() => setOpen(!open)}
        className={buttonClass({ variant: "accent", size: "sm", className: "h-9! pr-4! pl-3! text-sm!" })}>
        <ToggleLabel open={open}><Plus aria-hidden className="size-4" />Add notes</ToggleLabel>
      </button>
      {open && (
        <div role="group" aria-label="Add notes to" className="absolute top-11 right-0 z-40 w-max min-w-[260px] rounded-[14px] border border-line bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.14)]">
          <b className="block px-2 pt-1.5 pb-2 text-[13px] text-sub">Add notes to</b>
          {([["course", "Course", "For a class you are taking", GraduationCap], ["skill", "Skill", "For something you are learning", Lightbulb]] as const).map(([id, label, hint, Icon]) => (
            <button key={id} type="button" onClick={() => { trigger.current?.focus(); setOpen(false); onPick(id); }} className="flex w-full items-center gap-3 rounded-[10px] p-2.5 text-left hover:bg-fill">
              <span aria-hidden className="grid size-9 place-items-center rounded-[10px] bg-fill text-sub"><Icon className="size-[18px]" /></span>
              <span className="grid"><b className="text-sm text-ink">{label}</b><span className="text-xs text-muted">{hint}</span></span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** WORK-002..011: notes in course and skill folders (the Notes board), saved in Postgres. */
export function NotesTab({ creating, kind: creatingKind, onCreated }: TabViewProps) {
  const { data, error, retry, setData } = useApi<{ folders: Folder[]; notes: NoteRow[] }>("/api/workbook/notes");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const found = useApi<{ notes: NoteRow[] }>(search ? `/api/workbook/notes?${new URLSearchParams({ q: search })}` : null);
  const [openFolder, setOpenFolder] = useState<string | null>(null);
  const [menu, setMenu] = useState<{ id: string; mode: "main" | "colour" } | null>(null);
  // the name box: for a new folder of a section, an old folder, or "Unfiled" (which has no folder yet)
  const [naming, setNaming] = useState<{ kind: Section; folder?: Folder; unfiled?: boolean } | null>(null);
  const [picking, setPicking] = useState(false); // the "Add folder" list under Courses
  // ticking notes: for a summary, or (forQuiz) for a quiz
  const [selection, setSelection] = useState<{ folder: string; ids: string[]; forQuiz?: boolean } | null>(null);
  const [adding, setAdding] = useState<{ target: AddTarget; name: string } | null>(null);
  const [note, setNote] = useState<{ id: string | null; target: AddTarget; key: string } | null>(null);
  const [summary, setSummary] = useState<{ summary: Summary; name: string; target: AddTarget } | null>(null);
  const [summarising, setSummarising] = useState(false);
  const [quiz, setQuiz] = useState<{ folder: string; quizId: string; questions: number; notes: number; skipped: string[] } | null>(null);
  const [quizAsk, setQuizAsk] = useState<string | null>(null); // the folder being asked: all its notes, or chosen ones
  const [quizBusy, setQuizBusy] = useState<string | null>(null); // the folder whose quiz is being written
  const [drag, setDrag] = useState<string | null>(null);
  // the courses a folder can be made for: the ones of the current term
  const courses = useApi<{ courses: { code: string; title: string }[] }>(picking ? "/api/timeline/classes" : null);

  useEffect(() => {
    const t = setTimeout(() => setSearch(query.trim()), 250);
    return () => clearTimeout(t);
  }, [query]);

  // the folder menu closes on Escape or a click elsewhere
  useEffect(() => {
    if (!menu && !picking) return;
    const away = (e: Event) => { if (!(e.target as Element).closest?.("[data-folder-menu]")) { setMenu(null); setPicking(false); } };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // the focused item goes with the menu, so focus returns to the button that opened it
      document.activeElement?.closest("[data-folder-menu]")?.querySelector("button")?.focus();
      setMenu(null);
      setPicking(false);
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", key); };
  }, [menu, picking]);

  if (error) return <ErrorState message={error} onRetry={retry} />;
  if (!data) return <LoadingState label="Loading your notes" variant="list" />;
  const { folders, notes } = data;
  const inFolder = (id: string) => notes.filter((n) => (id === UNFILED ? !n.folder_id : n.folder_id === id))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
  const section = (s: Section) => folders.filter((f) => sectionOf(f) === s);
  const targetOf = (f: Folder | null): AddTarget => ({ folderId: f?.folder_id ?? null, courseCode: f?.extra?.course_code });

  const reload = () => { retry(); countsChanged(); };
  async function saveFolder(body: Record<string, unknown>, failed: string) {
    try {
      const r = await api<{ folder_id: string }>("/api/workbook/folders", { method: "POST", body: JSON.stringify(body) });
      reload();
      return r.folder_id;
    } catch (e) {
      toast.error(message(e, failed));
      return null;
    }
  }

  /** A name no other folder has: "New skill", "New skill 2"… */
  const freeName = (base: string) => {
    const taken = new Set(folders.map((f) => f.name.toLowerCase()));
    let name = base;
    for (let i = 2; taken.has(name.toLowerCase()); i++) name = `${base} ${i}`;
    return name;
  };

  async function addFolder(kind: Section, name: string, course?: string) {
    const id = await saveFolder({ name, kind, courseCode: course }, "The folder couldn’t be created.");
    if (id) setOpenFolder(id);
    return id;
  }

  const nameTaken = (name: string, but?: Folder) => folders.some((x) => x.folder_id !== but?.folder_id && x.name.toLowerCase() === name.toLowerCase());

  async function saveName(name: string) {
    const n = naming;
    if (!n) return;
    if (n.folder) {
      if (name !== n.folder.name) await saveFolder({ name, folderId: n.folder.folder_id }, "The folder couldn’t be renamed.");
    } else {
      const loose = n.unfiled ? inFolder(UNFILED).map((x) => x.note_id) : [];
      const id = await addFolder(n.kind, name);
      if (id && loose.length) {
        try {
          await api("/api/workbook/notes/move", { method: "POST", body: JSON.stringify({ noteIds: loose, folderId: id }) });
        } catch (e) {
          toast.error(message(e, "The folder was made, but the notes couldn’t be moved into it."));
        }
        reload();
      }
    }
    setNaming(null);
  }

  /** The name box hands the focus back to what had it, so give it to the menu's button first. */
  function startNaming(e: React.MouseEvent<HTMLElement>, what: NonNullable<typeof naming>) {
    e.currentTarget.closest("[data-folder-menu]")?.querySelector("button")?.focus();
    setMenu(null);
    setPicking(false);
    setNaming(what);
  }

  async function deleteNote(n: { note_id: string; title: string }) {
    if (!window.confirm(`Delete the note “${n.title}”? This also removes its file.`)) return false;
    try {
      await api(`/api/workbook/notes/${encodeURIComponent(n.note_id)}`, { method: "DELETE" });
      setSelection(null);
      reload();
      return true;
    } catch (e) {
      toast.error(message(e, "The note couldn’t be deleted."));
      return false;
    }
  }

  async function remove(f: Folder) {
    setMenu(null);
    const count = inFolder(f.folder_id).length;
    if (!window.confirm(`Delete the folder “${f.name}”?${count ? ` Its ${count === 1 ? "note stays" : `${count} notes stay`}, under “Unfiled”.` : ""}`)) return;
    try {
      await api(`/api/workbook/folders/${encodeURIComponent(f.folder_id)}`, { method: "DELETE" });
      reload();
    } catch (e) {
      toast.error(message(e, "The folder couldn’t be deleted."));
    }
  }

  /** Puts folder `id` where `to` is within its section, and saves the order of both sections. */
  async function move(id: string, to: number) {
    setMenu(null);
    const f = folders.find((x) => x.folder_id === id);
    if (!f) return;
    const own = section(sectionOf(f));
    const from = own.indexOf(f);
    if (to < 0 || to >= own.length || to === from) return;
    own.splice(to, 0, ...own.splice(from, 1));
    const other = folders.filter((x) => sectionOf(x) !== sectionOf(f));
    const next = sectionOf(f) === "course" ? [...own, ...other] : [...other, ...own];
    setData({ folders: next, notes });
    try {
      await api("/api/workbook/folders/order", { method: "POST", body: JSON.stringify({ folderIds: next.map((x) => x.folder_id) }) });
    } catch (e) {
      toast.error(message(e, "The order couldn’t be saved."));
      retry();
    }
  }

  async function summarise(f: Folder | null, name: string) {
    if (!selection?.ids.length || summarising) return;
    setSummarising(true);
    try {
      const r = await api<Summary>("/api/workbook/summaries", { method: "POST", body: JSON.stringify({ noteIds: selection.ids }) });
      setSummary({ summary: r, name, target: targetOf(f) });
    } catch (e) {
      toast.error(message(e, "The summary couldn’t be made just now."));
    }
    setSummarising(false);
  }

  /** A quiz written from these notes, saved on the Quizzes tab. */
  async function makeQuiz(id: string, f: Folder | null, name: string, noteIds: string[]) {
    if (!noteIds.length || quizBusy) return;
    setQuizAsk(null);
    setQuiz(null);
    setQuizBusy(id);
    try {
      const r = await api<{ quizId: string; questions: number; notes: number; skipped: string[] }>("/api/workbook/notes/quiz", {
        method: "POST",
        body: JSON.stringify({ noteIds: noteIds.slice(0, QUIZ_NOTES), title: `Quiz: ${name}`.slice(0, 200), courseCode: f?.extra?.course_code, requestKey: requestKey("quiz") }),
      });
      setQuiz({ folder: id, ...r });
      setSelection(null);
      countsChanged();
    } catch (e) {
      toast.error(message(e, "The quiz couldn’t be written just now."));
    }
    setQuizBusy(null);
  }

  const openNote = (id: string | null, target: AddTarget) => setNote({ id, target, key: id ?? requestKey("new") });

  function row(n: NoteRow, f: Folder | null, id: string, line: string) {
    const Icon = KINDS[kindOf(n.file_type)].Icon;
    const picking = selection?.folder === id;
    const checked = picking && selection.ids.includes(n.note_id);
    const most = selection?.forQuiz ? QUIZ_NOTES : SUMMARY_NOTES;
    return (
      <li key={n.note_id} className="flex items-center gap-1">
        <button type="button" data-no-motion {...(picking ? { role: "checkbox", "aria-checked": checked } : {})}
          onClick={() => {
            if (!picking) return openNote(n.note_id, targetOf(f));
            if (!checked && selection.ids.length >= most) return notify(`Choose at most ${most} notes.`);
            setSelection({ ...selection, ids: checked ? selection.ids.filter((x) => x !== n.note_id) : [...selection.ids, n.note_id] });
          }}
          className="flex min-w-0 flex-1 items-center gap-3 rounded-xl p-2.5 text-left hover:bg-page">
          {picking && (
            <span aria-hidden className={cn("grid size-[22px] shrink-0 place-items-center rounded-md border-2 border-accent text-white", checked ? "bg-accent" : "bg-surface")}>
              {checked && <Check className="size-3.5" />}
            </span>
          )}
          <span aria-hidden className="grid size-[38px] shrink-0 place-items-center rounded-[10px] bg-fill text-ink" style={{ boxShadow: `inset 0 0 0 1px ${line}` }}><Icon className="size-[18px]" /></span>
          <span className="grid min-w-0 flex-1 gap-0.5">
            <b className="truncate text-[15px] font-semibold text-ink" title={titleOf(n)}>{titleOf(n)}</b>
            <span className="truncate text-xs text-muted">{subOf(n)}</span>
          </span>
          <span className="shrink-0 text-right text-xs text-muted">Added<br /><b className="font-semibold text-sub">{dayOf(n.created_at, true)}</b></span>
        </button>
        {!picking && (
          <button type="button" aria-label={`Delete note ${titleOf(n)}`} title="Delete note" onClick={() => void deleteNote({ note_id: n.note_id, title: titleOf(n) })}
            className="grid size-8 shrink-0 place-items-center rounded-full text-muted hover:bg-[#fdecea] hover:text-red">
            <Trash2 aria-hidden className="size-4" />
          </button>
        )}
      </li>
    );
  }

  function folderCard(f: Folder | null, kind: Section, index: number, count: number) {
    const id = f?.folder_id ?? UNFILED;
    const list = inFolder(id);
    const colour = f ? COLOURS[f.color] ?? COLOURS[DEFAULTS[kind][index % DEFAULTS[kind].length]] : COLOURS.graphite;
    const tint = tintOf({ hex: colour });
    const code = f?.extra?.course_code;
    const name = f?.name ?? "Unfiled";
    const title = !f ? "Notes not in a folder" : kind === "course" ? name
      : list.length ? `${list.slice(0, 3).map(titleOf).join(", ")}${list.length > 3 ? " and more" : ""}` : "No topics yet";
    const last = [f?.updated_at, ...list.map((n) => n.updated_at)].filter((x): x is string => !!x).sort().pop();
    const kinds = list.reduce((m, n) => m.set(kindOf(n.file_type), (m.get(kindOf(n.file_type)) ?? 0) + 1), new Map<Kind, number>());
    const open = openFolder === id;
    const mine = menu?.id === id ? menu : null;
    const picked = selection?.folder === id ? selection.ids.length : 0;
    const own = section(kind);
    const menuItem = "flex w-full items-center gap-3 rounded-[10px] py-1.5 pr-3.5 pl-2 text-left text-sm font-bold text-ink hover:bg-fill disabled:opacity-40";
    const tile = "grid size-8 place-items-center rounded-[9px] bg-fill";

    return (
      <StackCard key={id} index={index} last={index === count - 1} tint={tint} tab={!f ? "Unfiled" : kind === "skill" ? name : code ?? "Custom"}
        selected={open} raised={!!mine} label={`${name}, ${list.length} ${list.length === 1 ? "note" : "notes"}`}
        onClick={() => { setOpenFolder(open ? null : id); setSelection(null); }}
        root={!f || open || mine ? undefined : {
          draggable: true,
          onDragStart: (e) => { setDrag(id); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", id); },
          onDragOver: (e) => { if (drag && own.some((x) => x.folder_id === drag)) e.preventDefault(); },
          onDrop: (e) => { e.preventDefault(); if (drag && drag !== id) void move(drag, own.findIndex((x) => x.folder_id === id)); setDrag(null); },
          onDragEnd: () => setDrag(null),
        }}
        corner={(
          <div data-folder-menu>
            <button type="button" aria-label={`Folder options for ${name}`} aria-haspopup="true" aria-expanded={!!mine} data-no-motion
              onClick={() => setMenu(mine ? null : { id, mode: "main" })}
              className="absolute top-3 right-3.5 z-[3] grid size-8 place-items-center rounded-full text-ink hover:bg-hover">
              <Ellipsis aria-hidden className="size-4" />
            </button>
            {mine && (
              <div className="absolute top-12 right-3.5 z-[5] w-max min-w-[190px] rounded-[14px] border border-line bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.14)]">
                {!f && (
                  // "Unfiled" is only the notes that have no folder: naming it makes the folder
                  <div className="grid">
                    <button type="button" className={menuItem} onClick={(e) => startNaming(e, { kind: "course", unfiled: true })}><span aria-hidden className={tile}><Pencil className="size-4" /></span>Rename</button>
                    <p className="max-w-[210px] px-2 pt-1 pb-1.5 text-xs text-muted">Saves these notes as a folder, which you can then recolour, move or delete.</p>
                  </div>
                )}
                {f && mine.mode === "main" && (
                  <div className="grid">
                    <button type="button" className={menuItem} onClick={(e) => startNaming(e, { kind, folder: f })}><span aria-hidden className={tile}><Pencil className="size-4" /></span>Rename</button>
                    <button type="button" className={menuItem} onClick={() => setMenu({ ...mine, mode: "colour" })}><span aria-hidden className={tile}><Palette className="size-4" /></span>Change colour</button>
                    <button type="button" className={menuItem} disabled={own[0] === f} onClick={() => void move(id, own.indexOf(f) - 1)}><span aria-hidden className={tile}><ArrowUp className="size-4" /></span>Move up</button>
                    <button type="button" className={menuItem} disabled={own[own.length - 1] === f} onClick={() => void move(id, own.indexOf(f) + 1)}><span aria-hidden className={tile}><ArrowDown className="size-4" /></span>Move down</button>
                    <span aria-hidden className="mx-2 my-1 h-px bg-line" />
                    <button type="button" className={cn(menuItem, "text-red!")} onClick={() => void remove(f)}><span aria-hidden className="grid size-8 place-items-center rounded-[9px] bg-[#fdecea]"><Trash2 className="size-4" /></span>Delete folder</button>
                  </div>
                )}
                {f && mine.mode === "colour" && (
                  <div className="grid gap-2.5 p-1.5">
                    <b className="text-sm text-ink">Folder colour</b>
                    <div className="grid grid-cols-[repeat(4,28px)] gap-2.5">
                      {["", ...Object.keys(COLOURS)].map((c) => {
                        const t = tintOf({ hex: COLOURS[c] ?? COLOURS[DEFAULTS[kind][index % DEFAULTS[kind].length]] });
                        return (
                          <button key={c} type="button" aria-label={c || "Default"} title={c || "Default"} aria-pressed={(f.color || "") === c}
                            onClick={() => { setMenu(null); void saveFolder({ name, folderId: id, color: c }, "The colour couldn’t be changed."); }}
                            className="size-7 rounded-full border-2 aria-pressed:shadow-[0_0_0_2px_#fff,0_0_0_4px_#131313]" style={{ background: t.soft, borderColor: t.line }} />
                        );
                      })}
                    </div>
                    <button type="button" onClick={() => setMenu({ ...mine, mode: "main" })} className="h-8 rounded-full bg-fill text-[13px] font-bold text-ink hover:bg-hover">Back</button>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
        drawer={
          <div className="mt-3.5 grid gap-3.5 border-t border-[#ededed] pt-4">
            <div className="flex flex-wrap gap-2.5">
              {selection?.folder === id && !selection.forQuiz ? (
                <button type="button" disabled={!picked || summarising} onClick={() => void summarise(f, name)}
                  className={buttonClass({ variant: "accent", size: "md", className: "h-11! flex-1" })}>
                  <Check aria-hidden className="size-4" />{summarising ? "Summarising…" : picked ? `Summarise ${picked} ${picked === 1 ? "note" : "notes"}` : "Tick notes below"}
                </button>
              ) : (
                <button type="button" disabled={!list.length} onClick={() => { setQuizAsk(null); setSelection({ folder: id, ids: [] }); }}
                  className={buttonClass({ variant: "accent", size: "md", className: "h-11! flex-1" })}>
                  <BuddyMark aria-hidden className="size-4" />Summarise notes
                </button>
              )}
              {selection?.folder === id && selection.forQuiz ? (
                <button type="button" disabled={!picked || !!quizBusy} onClick={() => void makeQuiz(id, f, name, selection.ids)} className={QUIZ_BUTTON}>
                  <GraduationCap aria-hidden className="size-4" />{quizBusy === id ? "Writing…" : picked ? `Quiz from ${picked} ${picked === 1 ? "note" : "notes"}` : "Tick notes below"}
                </button>
              ) : (
                <button type="button" disabled={!list.length || !!quizBusy} aria-expanded={quizAsk === id}
                  onClick={() => { setSelection(null); setQuizAsk(quizAsk === id ? null : id); }} className={QUIZ_BUTTON}>
                  <ToggleLabel open={quizAsk === id}><GraduationCap aria-hidden className="size-4" />{quizBusy === id ? "Writing…" : "Generate a quiz"}</ToggleLabel>
                </button>
              )}
              <button type="button" aria-label={`Add a note to ${name}`} title="Add a note" onClick={() => setAdding({ target: targetOf(f), name })}
                className="grid size-11 shrink-0 place-items-center rounded-full bg-fill text-text hover:bg-hover"><Plus aria-hidden className="size-4" /></button>
            </div>
            {quizAsk === id && (
              <div role="group" aria-label="Make the quiz from" className="grid gap-2 rounded-[14px] border border-line p-3.5">
                <b className="text-sm text-ink">Make the quiz from</b>
                <div className="flex flex-wrap gap-2">
                  <Button variant="secondary" size="sm" onClick={() => void makeQuiz(id, f, name, list.map((n) => n.note_id))}>
                    {list.length > QUIZ_NOTES ? `Newest ${QUIZ_NOTES} notes` : `Whole folder (${list.length} ${list.length === 1 ? "note" : "notes"})`}
                  </Button>
                  <Button variant="secondary" size="sm" onClick={() => { setQuizAsk(null); setSelection({ folder: id, ids: [], forQuiz: true }); }}>Choose notes</Button>
                </div>
              </div>
            )}
            {quizBusy === id && <p role="status" className="rounded-[14px] bg-page px-3.5 py-3 text-[13px] text-sub">Polaris is writing questions from your notes. This can take a minute.</p>}
            {quiz?.folder === id && (
              <div role="status" className="flex flex-wrap items-center gap-3 rounded-[14px] border border-line p-3.5">
                <span aria-hidden className="grid size-10 place-items-center rounded-xl bg-fill"><GraduationCap className="size-[18px]" /></span>
                <span className="mr-auto grid">
                  <b className="text-sm text-ink">Quiz added</b>
                  <span className="text-xs text-muted">{quiz.questions} {quiz.questions === 1 ? "question" : "questions"} from {quiz.notes} {quiz.notes === 1 ? "note" : "notes"}. Practice only.</span>
                  {quiz.skipped.length > 0 && <span className="text-xs text-muted">No text to use in: {quiz.skipped.join(", ")}</span>}
                </span>
                <Link href={ROUTES.quiz(quiz.quizId)} className="text-sm font-bold text-accent">Start quiz</Link>
                <Link href={`${ROUTES.workbook}?tab=quizzes`} className="text-sm font-bold text-accent">Open Quizzes</Link>
              </div>
            )}
            <section aria-label={`Notes in ${name}`}>
              <div className="flex items-center gap-2 pb-1.5">
                <b className="text-sm font-extrabold text-ink">Notes</b>
                <CountPill>{list.length}</CountPill>
                {selection?.folder === id ? (
                  <span className="ml-auto flex items-center gap-2.5 text-xs text-muted">{picked} selected
                    <button type="button" onClick={() => setSelection(null)} className="h-7 rounded-full border border-line-strong px-3 font-bold text-ink hover:bg-fill">Cancel</button>
                  </span>
                ) : <span className="ml-auto text-xs text-muted">Newest first</span>}
              </div>
              {list.length ? <ul>{list.map((n) => row(n, f, id, tint.mid))}</ul>
                : <p className="px-1 py-3 text-sm text-muted">No notes yet. Add one with the plus button.</p>}
            </section>
          </div>
        }>
        <span className="flex items-start gap-3 pr-11">
          <b className="min-w-0 flex-1 text-base leading-[1.3] font-bold wrap-anywhere text-ink">{title}</b>
          {last && <span className="shrink-0 pt-0.5 text-xs text-muted">Updated {dayOf(last)}</span>}
        </span>
        {kinds.size > 0 && (
          <span className="mt-1.5 flex flex-wrap gap-2">
            {[...kinds].map(([k, n]) => {
              const Icon = KINDS[k].Icon;
              return (
                <span key={k} title={`${n} ${n === 1 ? KINDS[k].label : KINDS[k].plural}`} className="flex h-7 items-center gap-1.5 rounded-full bg-fill pr-2.5 pl-2 text-xs font-bold text-ink" style={{ boxShadow: `inset 0 0 0 1px ${tint.mid}` }}>
                  <Icon aria-hidden className="size-3.5" />{n}<span className="sr-only">{n === 1 ? KINDS[k].label : KINDS[k].plural}</span>
                </span>
              );
            })}
          </span>
        )}
      </StackCard>
    );
  }

  const unfiled = inFolder(UNFILED).length;
  // the header's "Add notes": the folder is chosen in the dialog
  const choices = creating && creatingKind ? [
    ...section(creatingKind).map((f) => ({ label: f.name, value: targetOf(f) })),
    ...(creatingKind === "course" ? [{ label: "Unfiled", value: targetOf(null) }] : []),
  ] : undefined;
  const closeAdd = () => { setAdding(null); if (creating) onCreated(false); };

  return (
    <div className="fade-in grid gap-3">
      <HeaderTools>
        <label className="flex h-9 w-64 max-w-full items-center gap-2 rounded-full border border-line-strong bg-surface px-3.5 focus-within:border-text">
          <Search aria-hidden className="size-4 text-muted" />
          <span className="sr-only">Search notes</span>
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search notes" className="min-w-0 flex-1 bg-transparent text-sm outline-none" />
        </label>
      </HeaderTools>
      {search && (
        <Panel title="Search results">
          {!found.data ? <LoadingState label="Searching" variant="list" /> : found.data.notes.length
            ? <ul>{found.data.notes.map((n) => row(n, folders.find((f) => f.folder_id === n.folder_id) ?? null, "search", "#e6e6e6"))}</ul>
            : <p className="px-1 py-2 text-sm text-muted">No notes match “{search}”.</p>}
        </Panel>
      )}
      <div className="isolate grid items-start gap-5 lg:grid-cols-2">
        {SECTIONS.map(({ id: kind, title }) => {
          const list = section(kind);
          const cards: (Folder | null)[] = kind === "course" && unfiled ? [...list, null] : list;
          return (
            <Panel key={kind} title={<span className="inline-flex items-center gap-2">{title}<CountPill>{list.length}</CountPill></span>}
              action={
                <span className="relative block" data-folder-menu>
                  <button type="button" aria-label={`Add a folder to ${title}`} aria-expanded={kind === "course" ? picking : undefined}
                    onClick={(e) => { if (kind === "course") setPicking(!picking); else startNaming(e, { kind: "skill" }); }}
                    className="flex h-[34px] items-center gap-1.5 rounded-full border border-line-strong bg-surface pr-3.5 pl-2.5 text-sm font-bold text-text hover:border-disabled hover:bg-fill">
                    <Plus aria-hidden className="size-4" />Add folder
                  </button>
                  {kind === "course" && picking && (
                    <span className="absolute top-10 right-0 z-40 grid max-h-72 w-[280px] overflow-y-auto rounded-[14px] border border-line bg-surface p-1.5 shadow-[0_12px_32px_rgba(0,0,0,0.14)]">
                      {!courses.data && !courses.error && <span className="p-2 text-[13px] text-muted">Loading your courses…</span>}
                      {courses.data?.courses.filter((c) => !folders.some((f) => f.extra?.course_code === c.code)).map((c) => (
                        <button key={c.code} type="button" onClick={() => { setPicking(false); void addFolder("course", freeName(c.title), c.code); }} className="rounded-[10px] px-2.5 py-2 text-left hover:bg-fill">
                          <b className="block text-[13px] text-ink">{c.code}</b><span className="block truncate text-xs text-muted">{c.title}</span>
                        </button>
                      ))}
                      <button type="button" onClick={(e) => startNaming(e, { kind: "course" })} className="rounded-[10px] px-2.5 py-2 text-left text-[13px] font-bold text-ink hover:bg-fill">Custom folder</button>
                    </span>
                  )}
                </span>
              }>
              {cards.length ? cards.map((f, i) => folderCard(f, kind, i, cards.length))
                : <p className="px-1 py-3 text-sm text-muted">No {kind} folders yet. Use “Add folder”.</p>}
            </Panel>
          );
        })}
      </div>

      {(adding || creating) && (
        <AddNoteDialog target={adding?.target ?? targetOf(null)} choices={adding ? undefined : choices} folderName={adding?.name ?? ""}
          onClose={closeAdd}
          onAdded={(folderId) => { closeAdd(); setOpenFolder(folderId ?? UNFILED); retry(); }}
          onWrite={(to) => { closeAdd(); openNote(null, to); }} />
      )}
      {note && (
        <NoteDialog key={note.key} noteId={note.id} folders={folders} target={note.target}
          onChanged={(id) => {
            retry();
            // a new note now has an id: reopen it as that note, so flashcards can be made from it
            if (id && !note.id) setNote({ id, target: note.target, key: id });
          }}
          onDelete={async () => {
            const n = notes.find((x) => x.note_id === note.id);
            return !!n && deleteNote({ note_id: n.note_id, title: titleOf(n) });
          }}
          onClose={() => setNote(null)} />
      )}
      {naming && (
        <NameDialog heading={naming.folder || naming.unfiled ? "Rename folder" : "New folder"}
          sub={naming.unfiled ? "These notes move into a folder with this name" : naming.kind === "course" ? "Under Courses" : "Under Skills"}
          initial={naming.folder?.name} action={naming.folder || naming.unfiled ? "Save" : "Create"}
          taken={(name) => nameTaken(name, naming.folder)} onSave={saveName} onClose={() => setNaming(null)} />
      )}
      {summary && (
        <SummaryDialog summary={summary.summary} folderName={summary.name} target={summary.target} onClose={() => setSummary(null)}
          onSaved={() => { setSummary(null); setSelection(null); retry(); }} />
      )}
    </div>
  );
}
