"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { Semester } from "./types";

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const LEAD_DAYS = 21;

/** True from three weeks before the semester's last month ends ("Dec 2026" means 31 Dec 2026). */
export function nearEnd(to: string, now = new Date()): boolean {
  const [mon, year] = to.toLowerCase().split(" ");
  const m = MONTHS.indexOf(mon?.slice(0, 3) ?? "");
  if (m < 0 || !Number(year)) return false;
  const end = new Date(Number(year), m + 1, 0, 23, 59, 59);
  return now.getTime() >= end.getTime() - LEAD_DAYS * 86_400_000;
}

/** At the end of the semester, asks for the SPI the student received; once entered it shows on the semester instead. */
export function SpiPrompt({ semester, spi, onSave }: { semester: Semester; spi: string; onSave: (value: string) => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  if (spi || !nearEnd(semester.to)) return null;

  function save(e: React.FormEvent) {
    e.preventDefault();
    const n = Number(value);
    if (!value.trim() || !Number.isFinite(n) || n < 0 || n > 10) return setError("Enter your SPI as a number from 0 to 10, for example 8.4.");
    onSave(n.toFixed(2));
  }

  return (
    <form onSubmit={save} className="flex flex-wrap items-center gap-3 rounded-xl border border-[#bfe3de] bg-[#f0f8f7] px-4 py-3">
      <div className="mr-auto">
        <p className="text-sm font-bold">Semester {semester.n} is almost over. What was your SPI?</p>
        <p className="text-xs text-muted">Stays on this device and only shows on your plan.</p>
      </div>
      <label className="sr-only" htmlFor="spi">SPI</label>
      <input id="spi" inputMode="decimal" value={value} onChange={(e) => { setValue(e.target.value); setError(""); }} placeholder="e.g. 8.4"
        aria-invalid={!!error} aria-describedby={error ? "spi-error" : undefined}
        className="h-9 w-28 rounded-full border border-line-strong bg-surface px-4 text-sm outline-none focus-visible:ring-2 focus-visible:ring-teal" />
      <Button variant="accent" size="sm" type="submit">Save SPI</Button>
      {error && <p id="spi-error" role="alert" className="basis-full text-xs text-[#a3271f]">{error}</p>}
    </form>
  );
}
