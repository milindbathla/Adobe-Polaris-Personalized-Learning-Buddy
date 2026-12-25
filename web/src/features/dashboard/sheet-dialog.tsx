"use client";

import { X } from "lucide-react";
import { trap } from "@/components/ui/drawer";
import type { SheetResult } from "@/types/onboarding";

/** What the uploaded grade sheet gave: CPI, each semester's SPI and courses, and what was added to the record. */
export function SheetDialog({ result, onClose }: { result: SheetResult; onClose: () => void }) {
  const { saved, skipped, unknown, cgpa, sems } = result;
  return (
    <dialog ref={(el) => { if (el && !el.open) el.showModal(); }} aria-labelledby="sheet-title" onKeyDown={trap}
      onCancel={(e) => { e.preventDefault(); onClose(); }} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      className="m-auto max-h-[calc(100dvh-64px)] w-[min(674px,calc(100vw-32px))] rounded-[20px] bg-surface p-0 text-text shadow-[0_24px_64px_rgba(0,0,0,0.28)] backdrop:bg-ink/35">
      {/* the padding is on this inner box, so a click on it is not a click on the backdrop */}
      <div className="px-6 pt-5 pb-5">
        <div className="flex items-center gap-2 pb-2">
          <h2 id="sheet-title" className="text-xl font-extrabold text-ink">Your grade sheet</h2>
          {cgpa && <span className="rounded-full bg-hover px-2.5 py-0.5 text-xs font-bold text-sub tabular-nums">CPI {cgpa}</span>}
          <button type="button" aria-label="Close" onClick={onClose} className="ml-auto grid size-[34px] shrink-0 place-items-center rounded-full bg-fill text-ink hover:bg-hover">
            <X aria-hidden className="size-4" />
          </button>
        </div>
        <p className="text-sm text-sub">
          {saved} {saved === 1 ? "course" : "courses"} added to your record.
          {skipped > 0 && ` ${skipped} left out (already on record, current, not passed or not recognised).`}
          {unknown.length > 0 && ` Not recognised: ${unknown.join(", ")}.`}
        </p>
        {sems.map((sem) => (
          <section key={sem.n} aria-labelledby={`sheet-sem-${sem.n}`} className="pt-5">
            <div className="flex items-baseline gap-2 pb-1">
              <h3 id={`sheet-sem-${sem.n}`} className="text-[15px] font-extrabold text-ink">Semester {sem.n}</h3>
              {sem.spi && <span className="text-[13px] text-muted tabular-nums">SPI {sem.spi}{sem.calculated ? " (calculated)" : ""}</span>}
            </div>
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="border-b border-line text-xs text-muted">
                  <th className="py-1.5 font-semibold">Course</th>
                  <th className="py-1.5 font-semibold">Grade</th>
                  <th className="py-1.5 font-semibold">Credits</th>
                  <th className="py-1.5 text-right font-semibold">Record</th>
                </tr>
              </thead>
              <tbody>
                {sem.rows.map((row, i) => (
                  <tr key={`${row.code}-${i}`} className="border-b border-fill">
                    <td className="py-2 font-bold text-ink">{row.code}</td>
                    <td className="py-2">{row.grade ?? "–"}</td>
                    <td className="py-2 tabular-nums">{row.credits ?? "–"}</td>
                    <td className="py-2 text-right text-xs text-muted">{row.added ? "Added" : "Left out"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        ))}
        <button type="button" onClick={onClose} className="mt-5 ml-auto flex h-[38px] items-center rounded-full bg-accent px-5 text-[13px] font-bold text-white hover:brightness-95">Done</button>
      </div>
    </dialog>
  );
}
