"use client";

import { Plus, X } from "lucide-react";
import { useState } from "react";
import { Drawer } from "@/components/ui/drawer";
import { notify } from "@/components/ui/toast";
import { GRADES } from "@/features/onboarding/academics/grades";
import { api, ApiError } from "@/lib/api";
import { DARK, PILL } from "./shared";

const FIELD = "h-10 rounded-xl border border-line-strong bg-surface px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-teal";
type Row = { id: number; code: string; grade: string };
const row = (id: number): Row => ({ id, code: "", grade: "" });

/** Earlier semesters with nothing on record, and the way to add them. */
export function MissingSemesters({ numbers, months, onSaved }: { numbers: number[]; months: string[]; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const label = numbers.length === 1 ? `Semester ${numbers[0]} is` : `Semesters ${numbers.slice(0, -1).join(", ")} and ${numbers.at(-1)} are`;
  return (
    <section aria-label="Semesters with no record" className="flex flex-col overflow-hidden rounded-2xl border border-dashed border-line-strong bg-fill md:flex-row">
      <ul className="flex shrink-0 flex-col justify-center gap-5 border-b border-dashed border-line-strong px-5 py-5 md:w-[230px] md:border-r md:border-b-0">
        {numbers.map((n, i) => (
          <li key={n}>
            <b className="block text-base text-sub">Semester {n}</b>
            <span className="block text-[13px] text-muted">Missing</span>
            <span className="block text-xs text-muted">{months[i]}</span>
          </li>
        ))}
      </ul>
      <div className="flex flex-1 flex-col items-center justify-center gap-2 px-4 py-12 text-center">
        <b className="text-base text-sub">We don’t have this information yet</b>
        <span className="text-[13px] text-muted">{label} missing</span>
        <button type="button" className={DARK} aria-haspopup="dialog" onClick={() => setOpen(true)}>Add details to improve skill suggestions</button>
      </div>
      {open && <AddSemester numbers={numbers} months={months} onClose={() => setOpen(false)} onSaved={() => { setOpen(false); onSaved(); }} />}
    </section>
  );
}

function AddSemester({ numbers, months, onClose, onSaved }: { numbers: number[]; months: string[]; onClose: () => void; onSaved: () => void }) {
  const [semester, setSemester] = useState(numbers[0]);
  const [rows, setRows] = useState<Row[]>(() => [row(1), row(2), row(3)]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const change = (id: number, patch: Partial<Row>) => { setRows(rows.map((r) => (r.id === id ? { ...r, ...patch } : r))); setError(""); };

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const courses = rows.filter((r) => r.code.trim() || r.grade).map(({ code, grade }) => ({ code, grade }));
    if (!courses.length) return setError("Add at least one course.");
    setBusy(true);
    setError("");
    try {
      await api("/api/roadmap/past-semester", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ semester, courses }) });
      notify(`Semester ${semester} saved.`);
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError && err.detail ? err.detail : "That couldn’t be saved. Try again.");
      setBusy(false);
    }
  }

  return (
    <Drawer title="Add a past semester" subtitle="Type the courses you passed. They are saved as self-declared." onClose={onClose}
      footer={<>
        <button type="submit" form="past-semester" className={DARK} disabled={busy}>{busy ? "Saving…" : "Save semester"}</button>
        <button type="button" className={PILL} onClick={onClose} disabled={busy}>Cancel</button>
      </>}>
      <form id="past-semester" onSubmit={save} className="flex flex-col gap-4">
        <label className="flex flex-col gap-1.5 text-sm font-bold">Semester
          <select className={FIELD} value={semester} onChange={(e) => { setSemester(Number(e.target.value)); setError(""); }}>
            {numbers.map((n, i) => <option key={n} value={n}>Semester {n} ({months[i]})</option>)}
          </select>
        </label>
        <ul className="flex flex-col gap-2">
          {rows.map((r, i) => (
            <li key={r.id} className="flex items-center gap-2">
              <input className={`${FIELD} min-w-0 flex-1`} aria-label={`Course code, row ${i + 1}`} placeholder="Course code, e.g. MTH111" value={r.code} onChange={(e) => change(r.id, { code: e.target.value })} />
              <select className={`${FIELD} w-28`} aria-label={`Grade, row ${i + 1}`} value={r.grade} onChange={(e) => change(r.id, { grade: e.target.value })}>
                <option value="">Grade</option>
                {GRADES.filter((g) => g !== "F").map((g) => <option key={g}>{g}</option>)}
              </select>
              <button type="button" aria-label={`Remove row ${i + 1}`} disabled={rows.length === 1} onClick={() => setRows(rows.filter((x) => x.id !== r.id))}
                className="grid size-10 shrink-0 place-items-center rounded-full text-muted disabled:opacity-40"><X aria-hidden className="size-4" /></button>
            </li>
          ))}
        </ul>
        <button type="button" className={`${PILL} self-start`} disabled={rows.length >= 15} onClick={() => setRows([...rows, row(Math.max(...rows.map((r) => r.id)) + 1)])}>
          <Plus aria-hidden className="size-4" />Add course
        </button>
        {error && <p role="alert" className="text-sm font-bold text-[#a8231b]">{error}</p>}
      </form>
    </Drawer>
  );
}
