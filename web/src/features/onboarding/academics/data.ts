import { saveSection } from "@/features/profile/saved";
import { readStore, writeStore } from "../welcome/storage";
import { SUPPORTED_PROGRAMMES } from "./programmes";

/* The current Bachelor's programme and its semesters.
   Class 10 and 12 are not asked: no service reads or uses them. */

export type Status = "empty" | "done";
export type Vals = Record<string, string>;
export type Field = [key: string, label: string, placeholder: string];
export type Saved = {
  sem: number;
  cards: { cur: { v: Vals; status: Status } };
  sems: Record<number, { v: Vals; status: Status }>;
};

export const MAX_SEM = 8;
export const REQUIRED = ["university", "course"];
export const FIELDS: Field[] = [["university", "University", "e.g. your university"], ["course", "Degree and branch", "e.g. B.Tech, Mechanical"], ["batch", "Batch", "e.g. 2023–2027"], ["cgpa", "CPI so far", "e.g. 7.8"]];

/** Dropdowns that offer only their list: no "Other…" to type a programme that can't get a plan. */
export const NO_OTHER = new Set(["course"]);

/** Known answers are picked from a dropdown; "Other…" switches the field to typing. */
export const OPTIONS: Record<string, string[]> = {
  university: ["Your university"],
  // The programmes the planner has a curriculum for (kb.programme). Any other course can't get a plan, so it is not
  // offered; typed text is still matched against these and refused with the list when it fits none.
  course: SUPPORTED_PROGRAMMES,
  batch: ["2021–2025", "2022–2026", "2023–2027", "2024–2028", "2025–2029", "2026–2030"],
  courses: ["3", "4", "5", "6", "7", "8", "9", "10", "11", "12"],
  backlogs: ["None", "1", "2", "3 or more"],
};

export const SEM_FIELDS: Field[] = [["spi", "SPI or SGPA", "e.g. 8.6"], ["credits", "Credits earned", "e.g. 22"], ["courses", "Courses", "e.g. 5"], ["backlogs", "Backlogs", "e.g. None"]];

export const missing = (v: Vals) => REQUIRED.filter((k) => !String(v[k] || "").trim());
export const pickFields = (fields: Field[], v?: Vals | null): Vals =>
  Object.fromEntries(fields.map(([k]) => [k, String(v?.[k] || "").trim()]));

/** Reads the saved answers, or gives a blank form when `stored` is false (server render). */
export function loadSaved(stored: boolean): Saved {
  const get = <T,>(key: string, fallback: T) => (stored ? readStore<T>(key, fallback) : fallback);
  const cur: Vals = { ...get<Vals | null>("acadPart", null), ...get<Vals | null>("acad", null) };
  const v = pickFields(FIELDS, cur);
  const sems: Saved["sems"] = {};
  for (let n = 1; n <= MAX_SEM; n++) {
    const s = pickFields(SEM_FIELDS, get<Vals | null>(`acadSem${n}`, null));
    sems[n] = { v: s, status: s.spi ? "done" : "empty" };
  }
  const sem = parseInt(cur.semester, 10) || 0;
  return { sem: sem > MAX_SEM ? 0 : sem, cards: { cur: { v, status: missing(v).length ? "empty" : "done" } }, sems };
}

export function persist(s: Saved) {
  // Also kept on the account, so a new browser session starts from it.
  void saveSection("journey", { sem: s.sem, cards: s.cards, sems: s.sems });
  const v = s.cards.cur.v;
  writeStore("acad", { ...readStore<Vals | null>("acad", null), ...v, semester: s.sem ? String(s.sem) : "" });
  writeStore("acadPart", null);
  if (s.cards.cur.status === "done") writeStore("course", v.course);
  if (s.sem) writeStore("sem", String(s.sem));
  // a journey saved on the account may not carry every semester
  for (let n = 1; n <= MAX_SEM; n++) {
    const sem = s.sems[n]?.v;
    writeStore(`acadSem${n}`, sem && Object.values(sem).some(Boolean) ? sem : null);
  }
  writeStore("aj", { cur: s.cards.cur.status });
}
