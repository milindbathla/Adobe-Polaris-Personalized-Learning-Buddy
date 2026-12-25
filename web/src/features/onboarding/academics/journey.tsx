"use client";

import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import {
  FIELDS, MAX_SEM, NO_OTHER, OPTIONS, REQUIRED, SEM_FIELDS,
  loadSaved, missing, persist, pickFields,
  type Field, type Saved, type Vals,
} from "./data";
import { average, GRADES, matchesCpi, semesterCounts } from "./grades";
import { readStore, writeStore } from "../welcome/storage";
import type { CourseRow, GradesheetRead, OnboardingView } from "@/types/onboarding";

const cx = (...names: (string | false | undefined)[]) =>
  names.filter(Boolean).map((n) => `obac-${n}`).join(" ");

function DocIcon({ size }: { size: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
      <path d="M14 3v5h5" />
      <path d="M12 11v6M9 14h6" />
    </svg>
  );
}

function PenIcon({ size }: { size: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z" />
      <path d="M13.5 6.5l4 4" />
    </svg>
  );
}

function FileInput({ label, onFile }: { label: string; onFile: (file: File) => void }) {
  return (
    <input
      type="file"
      accept=".pdf,.txt,.csv,.md"
      aria-label={label}
      onChange={(e) => {
        const file = e.target.files?.[0];
        e.target.value = "";
        if (file) onFile(file);
      }}
    />
  );
}

const OTHER_VALUE = "__other";

/**
 * A dropdown drawn in the screen's own style (a native <select> opens the browser's unstyled list). The list is
 * placed on the page body, so the editor's scrolling body does not clip it.
 */
function Dropdown({ label, value, options, invalid, onChange, onOther }: {
  label: string;
  value: string;
  options: string[];
  invalid?: boolean;
  onChange: (value: string) => void;
  onOther?: () => void;
}) {
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const [box, setBox] = useState<{ left: number; top: number; width: number } | null>(null);
  const items = onOther ? [...options, OTHER_VALUE] : options;
  const [active, setActive] = useState(0);
  const open = !!box;

  const show = () => {
    const r = button.current?.closest("label")?.getBoundingClientRect();
    if (!r) return;
    setActive(Math.max(0, items.indexOf(value)));
    setBox({ left: r.left, top: r.bottom + 6, width: Math.max(r.width, 260) });
  };
  const hide = () => {
    setBox(null);
    button.current?.focus();
  };
  const pick = (v: string) => {
    hide();
    if (v === OTHER_VALUE) onOther?.();
    else onChange(v);
  };

  useEffect(() => {
    if (!open) return;
    list.current?.focus();
    const away = (e: Event) => {
      const t = e.target as Node;
      if (!list.current?.contains(t) && !button.current?.contains(t)) setBox(null);
    };
    // the list does not follow the page, so it closes when anything scrolls or resizes
    const shut = (e: Event) => {
      if (!list.current?.contains(e.target as Node)) setBox(null);
    };
    document.addEventListener("pointerdown", away);
    window.addEventListener("scroll", shut, true);
    window.addEventListener("resize", shut);
    return () => {
      document.removeEventListener("pointerdown", away);
      window.removeEventListener("scroll", shut, true);
      window.removeEventListener("resize", shut);
    };
  }, [open]);

  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-i="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  const onKey = (e: React.KeyboardEvent) => {
    const last = items.length - 1;
    const moves: Record<string, number> = { ArrowDown: Math.min(last, active + 1), ArrowUp: Math.max(0, active - 1), Home: 0, End: last };
    if (e.key in moves) {
      e.preventDefault();
      setActive(moves[e.key]);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      pick(items[active]);
    } else if (e.key === "Escape" || e.key === "Tab") {
      e.preventDefault();
      e.stopPropagation();
      hide();
    }
  };

  return (
    <>
      <button
        ref={button}
        type="button"
        className="obac-aj-sel"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? `${id}-list` : undefined}
        aria-label={`${label}: ${value || (invalid ? "required, not chosen" : "not chosen")}`}
        onClick={() => (open ? hide() : show())}
        onKeyDown={(e) => {
          if (!open && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
            e.preventDefault();
            show();
          }
        }}
        data-no-motion
      >
        <span className={value ? undefined : "obac-aj-selph"}>{value || "Select"}</span>
      </button>
      {box && createPortal(
        <ul
          ref={list}
          id={`${id}-list`}
          role="listbox"
          tabIndex={-1}
          aria-label={label}
          aria-activedescendant={`${id}-o${active}`}
          className="obac-dd"
          style={{ left: box.left, top: box.top, width: box.width }}
          onKeyDown={onKey}
        >
          {items.map((o, i) => (
            <li
              key={o}
              id={`${id}-o${i}`}
              data-i={i}
              role="option"
              aria-selected={o === value}
              className={["obac-dd-o", i === active && "obac-dd-on", o === OTHER_VALUE && "obac-dd-other"].filter(Boolean).join(" ")}
              onPointerMove={() => setActive(i)}
              onClick={() => pick(o)}
            >
              <span>{o === OTHER_VALUE ? "Other…" : o}</span>
              {o === value && (
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
              )}
            </li>
          ))}
        </ul>,
        document.body,
      )}
    </>
  );
}

function FieldBox({
  field: [key, label, placeholder], value, other, required, tried, note, onChange, onOther,
}: {
  field: Field;
  value: string;
  other: boolean;
  required?: boolean;
  tried?: boolean;
  /** Where the value came from, or why it is empty after reading a grade sheet. */
  note?: string;
  onChange: (value: string) => void;
  onOther: () => void;
}) {
  const need = !!required && !value.trim();
  const flagged = need && !!tried;
  const chip = flagged ? "Required" : note;
  const options = OPTIONS[key];
  const closed = NO_OTHER.has(key);
  const isSelect = !!options && (closed || (!other && (!value || options.includes(value))));
  const invalid = flagged ? true : undefined;
  return (
    <label className={cx("f", "aj-f", isSelect && "aj-fsel", flagged && "aj-need", flagged && "aj-err")}>
      <span>
        <span>{label}</span>
        {chip && <i className={cx("aj-chip", flagged || chip === "Not on sheet" ? "need" : "doc")}>{chip}</i>}
      </span>
      {isSelect ? (
        <Dropdown
          label={label}
          value={options.includes(value) ? value : ""}
          options={options}
          invalid={invalid}
          onOther={closed ? undefined : onOther}
          onChange={onChange}
        />
      ) : (
        <input
          type="text"
          name={key}
          autoComplete="off"
          inputMode={key === "cgpa" || key === "spi" ? "decimal" : key === "credits" ? "numeric" : undefined}
          autoFocus={other && !value}
          value={value}
          placeholder={placeholder}
          aria-invalid={invalid}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </label>
  );
}

/**
 * What the attached grade sheet gave, so each value can say where it came from, and the course rows as the student has
 * them now. The server keeps the read itself, so this survives a reload without the file.
 */
type Sheet = { name: string; read: GradesheetRead; rows: Record<number, CourseRow[]> };

const rowsOf = (read: GradesheetRead) => Object.fromEntries(Object.entries(read.sems).map(([n, sem]) => [n, sem.rows]));

/** The rows the student changed, added or removed, as Continue sends them. */
function corrections(sheet: Sheet) {
  return Object.entries(sheet.rows).flatMap(([n, rows]) => {
    const sem = sheet.read.sems[Number(n)];
    const removed = sem.rows
      .filter((was) => !rows.some((r) => r.code === was.code))
      .map((was) => ({ code: was.code, term: sem.term, remove: true }));
    const changed = rows
      .filter((row) => {
        const was = sem.rows.find((r) => r.code === row.code);
        return !was || was.grade !== row.grade || was.credits !== row.credits;
      })
      .map((row) => ({ ...row, term: sem.term }));
    return [...removed, ...changed];
  });
}

const creditsOf = (text: string) => {
  const n = Number(text);
  return text.trim() && n > 0 && n <= 30 ? n : null;
};

/**
 * The course rows of one past semester: correct a grade or credits, remove a wrong row, add a missing one. `typed`:
 * there is no grade sheet, so the student lists the semester's courses here themselves; the list starts open.
 */
function Courses({ rows, was, typed: own, onChange }: { rows: CourseRow[]; was: CourseRow[]; typed?: boolean; onChange: (rows: CourseRow[]) => void }) {
  const [open, setOpen] = useState(!!own);
  const [add, setAdd] = useState({ code: "", grade: "", credits: "" });
  const [problem, setProblem] = useState("");
  /** Credits as typed, so "4." can be on its way to "4.5". */
  const [typed, setTyped] = useState<Record<string, string | undefined>>({});

  const set = (code: string, patch: Partial<CourseRow>) => onChange(rows.map((r) => (r.code === code ? { ...r, ...patch } : r)));

  const removed = was.filter((w) => !rows.some((r) => r.code === w.code));
  const remove = (code: string) => {
    setTyped((t) => ({ ...t, [code]: undefined }));
    onChange(rows.filter((r) => r.code !== code));
  };
  /** Back where the sheet had it; rows the student added stay at the end. */
  const putBack = (row: CourseRow) => {
    const at = (r: CourseRow) => {
      const i = was.findIndex((w) => w.code === r.code);
      return i < 0 ? was.length : i;
    };
    onChange([...rows, row].sort((a, b) => at(a) - at(b)));
  };

  const addRow = () => {
    const code = add.code.replace(/\s/g, "").toUpperCase();
    const credits = creditsOf(add.credits);
    if (!/^[A-Z]{2,4}\d{3}[A-Z]?$/.test(code)) return setProblem("Type the course code like MTH101");
    if (rows.some((r) => r.code === code)) return setProblem(`${code} is already in this semester`);
    if (!add.grade || credits == null) return setProblem("Add the grade and the credits");
    onChange([...rows, { code, grade: add.grade, credits }]);
    setAdd({ code: "", grade: "", credits: "" });
    setProblem("");
  };

  if (!open) {
    return (
      <p className="obac-aj-rows">
        <b>{own ? "Your courses:" : "Courses on your sheet:"}</b> {rows.map((r) => `${r.code} ${r.grade ?? "no grade"}`).join(" · ")}{" "}
        <button type="button" className="obac-aj-ghost" onClick={() => setOpen(true)}>Edit courses</button>
      </p>
    );
  }
  return (
    <div className="obac-aj-courses">
      <div className="obac-aj-semh">
        <span className="obac-aj-sl">Courses · grade and credits</span>
        {rows.length > 0 && <button type="button" className="obac-aj-ghost" onClick={() => setOpen(false)}>Done</button>}
      </div>
      <ul>
        {rows.map((r) => {
          const old = was.find((w) => w.code === r.code);
          const changed = !old || old.grade !== r.grade || old.credits !== r.credits;
          return (
            <li key={r.code} className={cx(changed && "aj-changed")}>
              <b>{r.code}</b>
              <label className="obac-aj-cell">
                <Dropdown label={`${r.code} grade`} value={r.grade ?? ""} options={GRADES} onChange={(grade) => set(r.code, { grade })} />
              </label>
              <label className="obac-aj-cell">
                <input
                  type="text"
                  inputMode="decimal"
                  aria-label={`${r.code} credits`}
                  aria-invalid={r.credits == null && !!typed[r.code]?.trim()}
                  value={typed[r.code] ?? r.credits ?? ""}
                  onChange={(e) => {
                    setTyped((t) => ({ ...t, [r.code]: e.target.value }));
                    set(r.code, { credits: creditsOf(e.target.value) });
                  }}
                />
              </label>
              <button type="button" className="obac-aj-del" aria-label={`Remove ${r.code}`} title="Remove this course" onClick={() => remove(r.code)}>
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true">
                  <path d="M6 6l12 12M18 6 6 18" />
                </svg>
              </button>
            </li>
          );
        })}
      </ul>
      {removed.length > 0 && (
        <div className="obac-aj-add" role="group" aria-label="Removed courses">
          <span className="obac-aj-sl">Removed</span>
          {removed.map((w) => (
            <button key={w.code} type="button" className="obac-aj-ghost" aria-label={`Put back ${w.code}`} onClick={() => putBack(w)}>
              {w.code} · Put back
            </button>
          ))}
        </div>
      )}
      <div className="obac-aj-add" role="group" aria-label="Add a missing course">
        <span className="obac-aj-sl">{own ? (rows.length ? "Add another course" : "Add a course you took") : "Missing a course?"}</span>
        <label className="obac-aj-cell">
          <input type="text" aria-label="New course code" placeholder="Code" value={add.code} onChange={(e) => setAdd({ ...add, code: e.target.value })} />
        </label>
        <label className="obac-aj-cell">
          <Dropdown label="New course grade" value={add.grade} options={GRADES} onChange={(grade) => setAdd((a) => ({ ...a, grade }))} />
        </label>
        <label className="obac-aj-cell">
          <input type="text" inputMode="decimal" aria-label="New course credits" placeholder="Credits" value={add.credits} onChange={(e) => setAdd({ ...add, credits: e.target.value })} />
        </label>
        <button type="button" className="obac-aj-ghost" onClick={addRow}>Add course</button>
        {problem && <span className="obac-aj-msg" role="alert">{problem}</span>}
      </div>
    </div>
  );
}

export function Journey({ stored }: { stored: boolean }) {
  const [s, setS] = useState<Saved>(() => loadSaved(stored));
  /** "choose" until the student picks a way in: upload a grade sheet, or type the details. */
  const [manual, setManual] = useState(() => s.sem > 0 || Object.values(s.cards.cur.v).some(Boolean));
  const [sheet, setSheet] = useState<Sheet | null>(() => (stored ? readStore<Sheet | null>("acadSheet", null) : null));
  /** Without a grade sheet: every past semester's courses as the student typed them, all on this screen. */
  const [typedRows, setTypedRows] = useState<Record<number, CourseRow[]>>(() => (stored ? readStore<Record<number, CourseRow[]>>("acadRows", {}) : {}));
  const [reading, setReading] = useState("");
  const [readError, setReadError] = useState("");
  const [semSel, setSemSel] = useState(1);
  /** Dropdown fields switched to typing with "Other…". */
  const [other, setOther] = useState<Record<string, boolean>>({});
  /** Fields the student has changed or left empty: only they are flagged as required. */
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const edited = useRef(false);
  const box = useRef<HTMLElement>(null);
  /** Set when the student picks a way in, which removes the control they were on. */
  const moved = useRef(false);

  // Keeps keyboard and screen reader users on the card instead of dropping them to the top of the page.
  useEffect(() => {
    if (moved.current && document.activeElement === document.body) box.current?.focus({ preventScroll: true });
  }, [manual, reading]);

  // Everything typed is kept as it is typed; there is no separate Save.
  useEffect(() => {
    if (!edited.current) return;
    const t = setTimeout(() => persist(s), 500);
    return () => clearTimeout(t);
  }, [s]);

  const keepSheet = (next: Sheet | null) => {
    setSheet(next);
    writeStore("acadSheet", next);
  };

  const change = (fn: (prev: Saved) => Saved) => {
    edited.current = true;
    setError("");
    setS(fn);
  };
  const withCur = (prev: Saved, v: Vals): Saved => ({ ...prev, cards: { cur: { v, status: missing(v).length ? "empty" : "done" } } });
  const withSem = (v: Vals) => ({ v, status: v.spi ? "done" : "empty" }) as Saved["sems"][number];

  const setField = (key: string, value: string) => {
    setTouched((t) => ({ ...t, [key]: true }));
    change((prev) => withCur(prev, { ...prev.cards.cur.v, [key]: value }));
  };
  const setSemField = (n: number, key: string, value: string) =>
    change((prev) => ({ ...prev, sems: { ...prev.sems, [n]: withSem({ ...prev.sems[n].v, [key]: value }) } }));
  const setSem = (sem: number) => {
    change((prev) => ({ ...prev, sem }));
    setSemSel(Math.max(1, sem - 1));
  };
  const typeInstead = (key: string, set: (value: string) => void) => {
    set("");
    setOther((o) => ({ ...o, [key]: true }));
  };

  /** Reads the grade sheet and fills the form with it; what the sheet does not give is left as it was. */
  const upload = async (file: File) => {
    moved.current = true;
    setReading(file.name);
    setReadError("");
    setError("");
    try {
      const read = await api<GradesheetRead>(`/api/onboarding/gradesheet?${new URLSearchParams({ filename: file.name })}`, { method: "POST", body: file });
      change((prev) => {
        const v = { ...prev.cards.cur.v };
        for (const key of ["course", "batch", "cgpa"] as const) {
          // an earlier sheet's value must not outlive that sheet
          if (read[key] || v[key] === sheet?.read[key]) v[key] = read[key];
        }
        const sems = { ...prev.sems };
        for (let n = 1; n <= MAX_SEM; n++) {
          const next = { ...sems[n].v };
          for (const [key] of SEM_FIELDS) {
            const k = key as "spi" | "credits" | "courses" | "backlogs";
            const got = read.sems[n]?.[k];
            if (got || (next[k] && next[k] === sheet?.read.sems[n]?.[k])) next[k] = got ?? "";
          }
          sems[n] = withSem(next);
        }
        return { ...withCur(prev, v), sems, sem: read.semester || prev.sem };
      });
      keepSheet({ name: file.name, read, rows: rowsOf(read) });
      setSemSel(Math.max(1, (read.semester || s.sem) - 1));
      setOther({});
      setManual(true);
    } catch (e) {
      keepSheet(null);
      setReadError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t read the file. Try again, or enter the details yourself.");
    } finally {
      setReading("");
    }
  };

  const v = s.cards.cur.v;
  const semesters = Array.from({ length: MAX_SEM }, (_, i) => i + 1);
  const past = s.sem > 1 ? s.sem - 1 : 0;
  const shown = Math.min(semSel, past);

  /** The current CPI and past SPIs are on a 10-point scale; names the first one that is not. */
  const badScore = () => {
    const wrong = (x?: string) => !!x?.trim() && !(Number(x) >= 0 && Number(x) <= 10);
    if (s.sem !== 1 && wrong(v.cgpa)) return "CPI must be a number from 0 to 10";
    for (let n = 1; n < s.sem; n++) if (wrong(s.sems[n].v.spi)) return `Semester ${n} SPI must be a number from 0 to 10`;
    return "";
  };

  const noteFor = (value: string, read: string | undefined, calculated = false) => {
    if (!sheet) return "";
    if (!value) return "Not on sheet";
    return value === read ? (calculated ? "Calculated" : "From sheet") : "";
  };

  const need = [
    ...missing(v).map((k) => (k === "course" ? "degree" : k)),
    ...(s.sem ? [] : ["current semester"]),
  ];
  // The course history is required: the goal questions and the plan read it from the record and never ask for it.
  const noCourses = sheet
    ? (past > 0 && !Object.values(sheet.rows).some((rows) => rows.length) ? ["courses"] : [])
    : semesters.slice(0, past).filter((n) => !typedRows[n]?.length);
  if (noCourses.length) need.push(sheet ? "courses" : `semester ${noCourses.join(", ").replace(/, (\d+)$/, " and $1")} courses`);
  const ready = manual && !need.length && !badScore() && !reading;

  /** A typed semester's credits and course count follow its rows; the SPI stays as the student typed it. */
  const setTyped = (n: number, rows: CourseRow[]) => {
    const next = { ...typedRows, [n]: rows };
    setTypedRows(next);
    writeStore("acadRows", next);
    change((prev) => ({ ...prev, sems: { ...prev.sems, [n]: withSem({ ...prev.sems[n].v, ...semesterCounts(rows) }) } }));
  };

  /** A course correction changes what its semester adds up to; a printed SPI is left as the sheet had it. */
  const setRows = (n: number, rows: CourseRow[]) => {
    if (!sheet) return;
    keepSheet({ ...sheet, rows: { ...sheet.rows, [n]: rows } });
    const read = sheet.read.sems[n];
    const all = Object.values({ ...sheet.rows, [n]: rows }).flat();
    const scaled = sheet.read.scaleFits || matchesCpi(all, Number(sheet.read.cgpa) || null);
    const printed = !read.calculated && read.spi;
    // undefined leaves the box alone; "" empties it when no graded course is left
    const spi = !printed && scaled ? (average(rows)?.toFixed(2) ?? "") : undefined;
    change((prev) => ({ ...prev, sems: { ...prev.sems, [n]: withSem({ ...prev.sems[n].v, ...semesterCounts(rows), ...(spi === undefined ? {} : { spi }) }) } }));
  };

  /** Starts onboarding on the backend with these details; the chat takes it from there. */
  const send = async () => {
    setSending(true);
    setError("");
    const clean = pickFields(FIELDS, v);
    persist({ ...withCur(s, clean) });
    const courses = sheet ? [] : semesters.slice(0, past).flatMap((n) => (typedRows[n] ?? []).map((r) => ({ ...r, semester: n })));
    const body = { course: clean.course, semester: s.sem, cpi: s.sem > 1 ? clean.cgpa : "", sheet: !!sheet, corrections: sheet ? corrections(sheet) : [], courses };
    try {
      const { view } = await api<{ view: OnboardingView }>("/api/onboarding/academics", { method: "POST", body: JSON.stringify(body) });
      window.location.assign(view.done ? ROUTES.dashboard : ROUTES.onboard.about);
    } catch (e) {
      setSending(false);
      if (e instanceof ApiError && e.code === "SHEET_AGAIN") keepSheet(null);
      setError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t save. Check your connection and try again.");
    }
  };

  const hint = reading
    ? ""
    : !manual
      ? "Choose one way to add your details"
      : badScore() || (need.length ? `Add your ${need.join(", ").replace(/, ([^,]*)$/, " and $1")} to continue` : sending ? "Saving…" : "");

  return (
    <div className="obac-aj">
      <section ref={box} tabIndex={-1} className="obac-aj-box" aria-labelledby="aj-boxt" aria-busy={!!reading}>
        <div className="obac-aj-boxh">
          <h2 id="aj-boxt">Bachelor’s degree</h2>
          {manual && !reading && (
            <div className="obac-aj-source">
              {sheet && <span className="obac-aj-file">Filled from {sheet.name}. Check it and correct anything wrong.</span>}
              <label className="obac-aj-upb">
                <DocIcon size={18} />
                {sheet ? "Replace file" : "Upload grade sheet instead"}
                <FileInput label={sheet ? "Replace the grade sheet" : "Upload your grade sheet"} onFile={upload} />
              </label>
              {sheet && <button type="button" className="obac-aj-ghost" onClick={() => keepSheet(null)}>Remove file</button>}
            </div>
          )}
        </div>

        {readError && <p className="obac-aj-msg" role="alert">{readError}</p>}

        {reading ? (
          <div className="obac-aj-reading" role="status">
            <DocIcon size={30} />
            <b>Reading {reading}</b>
            <span>This can take a minute.</span>
            <div className="obac-aj-scan" aria-hidden="true" />
          </div>
        ) : !manual ? (
          <div className="obac-aj-ways">
            <label className="obac-aj-way">
              <span className="obac-aj-di"><DocIcon size={26} /></span>
              <b>Upload your grade sheet</b>
              <span>We read it and fill in the details. You check them.</span>
              <span className="obac-aj-dc" aria-hidden="true">Choose PDF</span>
              <FileInput label="Upload your grade sheet" onFile={upload} />
            </label>
            <span className="obac-aj-or">or</span>
            <button type="button" className="obac-aj-way" onClick={() => { moved.current = true; setReadError(""); setManual(true); }} data-no-motion>
              <span className="obac-aj-di"><PenIcon size={26} /></span>
              <b>Enter it yourself</b>
              <span>Type your degree, semester and the courses you took.</span>
              <span className="obac-aj-dc obac-aj-dc2" aria-hidden="true">Enter details</span>
            </button>
          </div>
        ) : (
          <div className="obac-aj-form">
            <fieldset className="obac-aj-semh">
              <legend className="obac-aj-sl">Current semester</legend>
              <div className="obac-aj-sems">
                {semesters.map((n) => (
                  <label key={n} className="obac-aj-rad">
                    <input type="radio" name="aj-sem" checked={s.sem === n} onChange={() => setSem(n)} aria-label={`Semester ${n}`} />
                    <span>{n}</span>
                  </label>
                ))}
              </div>
            </fieldset>

            <div className={cx("aj-grid", "four", "aj-main")}>
              {/* a first-semester student has no CPI yet */}
              {FIELDS.filter(([key]) => !(key === "cgpa" && s.sem === 1)).map((field) => {
                const key = field[0];
                const set = (value: string) => setField(key, value);
                const read = key === "university" ? undefined : sheet?.read[key as "course" | "batch" | "cgpa"];
                return (
                  <FieldBox
                    key={key}
                    field={field}
                    value={v[key] ?? ""}
                    other={!!other[key]}
                    required={REQUIRED.includes(key)}
                    tried={!!touched[key]}
                    note={noteFor(v[key], read)}
                    onChange={set}
                    onOther={() => typeInstead(key, set)}
                  />
                );
              })}
            </div>

            {past > 0 && (
              <div className="obac-aj-past">
                <div className="obac-aj-semh">
                  <span className="obac-aj-sl">Past semesters · courses needed</span>
                  <div className="obac-aj-sems" role="group" aria-label="Past semester to show">
                    {semesters.slice(0, past).map((n) => {
                      const added = sheet ? !!s.sems[n].v.spi.trim() : !!typedRows[n]?.length;
                      return (
                        <button key={n} type="button" className={cx("aj-sem", added && "ok")} aria-pressed={shown === n} aria-label={`Semester ${n}${added ? ", added" : ""}`} onClick={() => setSemSel(n)}>
                          {n}
                        </button>
                      );
                    })}
                  </div>
                </div>
                <div className={cx("aj-grid", "four")}>
                  {SEM_FIELDS.map((field) => {
                    const key = field[0] as "spi" | "credits" | "courses" | "backlogs";
                    const set = (value: string) => setSemField(shown, key, value);
                    const read = sheet?.read.sems[shown];
                    return (
                      <FieldBox
                        key={`${shown}-${key}`}
                        field={field}
                        value={s.sems[shown].v[key] ?? ""}
                        other={!!other[`${shown}-${key}`]}
                        note={noteFor(s.sems[shown].v[key], read?.[key], key === "spi" && read?.calculated)}
                        onChange={set}
                        onOther={() => typeInstead(`${shown}-${key}`, set)}
                      />
                    );
                  })}
                </div>
                {sheet?.read.sems[shown] && (
                  <Courses key={`${sheet.name}-${shown}`} rows={sheet.rows[shown]} was={sheet.read.sems[shown].rows} onChange={(rows) => setRows(shown, rows)} />
                )}
                {!sheet && (
                  <Courses key={`typed-${shown}`} typed rows={typedRows[shown] ?? []} was={typedRows[shown] ?? []} onChange={(rows) => setTyped(shown, rows)} />
                )}
              </div>
            )}
          </div>
        )}
      </section>

      <div className="obac-aj-foot">
        <div className="obac-aj-footin">
          {error ? <span className="obac-aj-hint" role="alert">{error}</span> : hint && <span className="obac-aj-hint" role="status">{hint}</span>}
          <button type="button" className={`obwf-cta obwf-primary`} disabled={!ready || sending} onClick={send} data-no-motion>
            Continue <span aria-hidden="true">→</span>
          </button>
        </div>
      </div>
    </div>
  );
}
