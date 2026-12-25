"use client";

import { Check, Play, X } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { CodeLanguage, QuizQuestion, SampleRun } from "./types";

/** The visible sample tests of a code question, and a Run button that checks the code against them only. */
export function CodeRun({ quizId, index, question, code, language }: { quizId: string; index: number; question: QuizQuestion; code: string; language: CodeLanguage }) {
  const [run, setRun] = useState<{ index: number; out: SampleRun } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const samples = question.samples ?? [];
  const out = run?.index === index ? run.out : null;

  async function go() {
    setBusy(true);
    setError(null);
    try {
      const res = await api<SampleRun>(`/api/quizzes/${encodeURIComponent(quizId)}/run`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ index, code, language }),
      });
      setRun({ index, out: res });
    } catch (e) {
      setError(e instanceof Error ? e.message : "The code could not be run.");
    } finally {
      setBusy(false);
    }
  }

  if (!samples.length) return null;
  const rows = out?.results ?? samples.map((s) => ({ ...s, output: undefined as string | undefined, passed: undefined as boolean | undefined }));
  return (
    <div className="grid gap-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-bold text-muted">Sample tests</h3>
        <Button variant="secondary" size="sm" disabled={busy} onClick={() => void go()}>
          <Play aria-hidden className="size-3.5" />{busy ? "Running…" : "Run code"}
        </Button>
      </div>
      <table className="w-full overflow-hidden rounded-xl border border-line text-left font-mono text-[13px]">
        <thead className="bg-fill font-sans text-xs text-muted">
          <tr><th className="px-3 py-1.5">Input</th><th className="px-3 py-1.5">Expected</th>{out && <th className="px-3 py-1.5">Your output</th>}</tr>
        </thead>
        <tbody>
          {rows.map((r, k) => (
            <tr key={k} className="border-t border-line">
              <td className="px-3 py-1.5 break-all">{r.input}</td>
              <td className="px-3 py-1.5 break-all">{r.expected}</td>
              {out && (
                <td className={cn("px-3 py-1.5 break-all", r.passed ? "text-[#2f7d4f]" : "text-[#a3271f]")}>
                  <span className="inline-flex items-center gap-1">
                    {r.passed ? <Check aria-hidden className="size-3.5" /> : <X aria-hidden className="size-3.5" />}
                    {r.output}<span className="sr-only">{r.passed ? " (pass)" : " (fail)"}</span>
                  </span>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      <p aria-live="polite" className="text-xs text-muted">
        {error || out?.error ? <span className="text-[#a3271f]">{error ?? out?.error}</span>
          : out ? `${out.passed} of ${out.total} sample tests pass. ${out.hidden ? `${out.hidden} more hidden tests run when you submit.` : ""}`
          : "Run your code to check it against these samples. Running does not submit or grade it."}
      </p>
    </div>
  );
}
