"use client";

import { useState } from "react";
import { cn } from "@/lib/cn";
import { track } from "@/lib/track";

const NPS_KEY = "metrics:nps-asked";
const seen = () => { try { return !!localStorage.getItem(NPS_KEY); } catch { return true; } };

/** After a recommended quiz: "Was this useful?" 1 to 5, and once, after the student's first one, the 0 to 10 survey. */
export function FeedbackPrompt({ quizId }: { quizId: string }) {
  const [step, setStep] = useState<"rate" | "nps" | "done">("rate");
  const [first] = useState(() => !seen());

  function rate(n: number) {
    track({ kind: "rating", value: n, ref: quizId });
    if (first) setStep("nps"); else setStep("done");
  }
  function score(n: number) {
    track({ kind: "nps", value: n, ref: quizId });
    try { localStorage.setItem(NPS_KEY, "1"); } catch { /* the survey may be asked again; that is harmless */ }
    setStep("done");
  }

  if (step === "done") return <p role="status" className="text-sm text-sub">Thanks, that helps make Polaris better.</p>;
  const scale = step === "rate" ? [1, 2, 3, 4, 5] : Array.from({ length: 11 }, (_, i) => i);
  return (
    <section aria-label="Feedback" className="grid gap-2 rounded-2xl border border-hover bg-fill p-3">
      <p id="fb-q" className="text-sm font-bold text-ink">
        {step === "rate" ? "Was this quiz a useful thing for Polaris to recommend?" : "How likely are you to recommend Polaris to a friend?"}
      </p>
      <div role="group" aria-labelledby="fb-q" className="flex flex-wrap gap-1.5">
        {scale.map((n) => (
          <button key={n} type="button" onClick={() => (step === "rate" ? rate(n) : score(n))}
            className={cn("grid size-9 place-items-center rounded-full border-2 border-line-strong bg-surface text-sm font-bold text-text hover:bg-hover")}>{n}</button>
        ))}
      </div>
      <p className="flex justify-between text-xs text-muted">
        <span>{step === "rate" ? "1 = not useful" : "0 = not at all likely"}</span><span>{step === "rate" ? "5 = very useful" : "10 = extremely likely"}</span>
      </p>
    </section>
  );
}
