"use client";

import { ArrowRight, UploadCloud } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, ApiError, read } from "@/lib/api";
import { cn } from "@/lib/cn";
import { APP_NAME, ASSISTANT_NAME, ROUTES } from "@/lib/constants";
import type { User } from "@/types/core";
import type { SheetResult } from "@/types/onboarding";
import { SheetDialog } from "./sheet-dialog";
import type { ResumeItem } from "./types";

/* ------------------------------------------------------------------ trigger */

/** `welcome`: no goal yet (a goal is optional, so this shows until one is added). `fresh`: also nothing to resume.
 *  `?empty=1` forces both for design review. A failed read means neither, so the normal cards (with their own error states) show. */
async function probe(): Promise<{ welcome: boolean; fresh: boolean }> {
  if (new URLSearchParams(window.location.search).get("empty") === "1") return { welcome: true, fresh: true };
  try {
    const [resume, me] = await Promise.all([read<ResumeItem[]>("/api/dashboard/resume"), read<User>("/api/me")]);
    const none = me.goal.title === "No goal set";
    return { welcome: none, fresh: none && !resume.length };
  } catch {
    return { welcome: false, fresh: false };
  }
}

// The hero, the resume column and the goal column each ask; they share one set of reads while they mount together.
let shared: { at: number; result: ReturnType<typeof probe> } | null = null;
function isEmpty() {
  if (!shared || Date.now() - shared.at > 1000) shared = { at: Date.now(), result: probe() };
  return shared.result;
}

/** Both false while loading (`known` says when they are real), so a populated dashboard never flashes the empty one. */
export function useDashboardEmpty() {
  const [state, setState] = useState({ welcome: false, fresh: false, known: false });
  useEffect(() => {
    let live = true;
    const run = () => void isEmpty().then((v) => live && setState({ ...v, known: true }));
    run();
    window.addEventListener("buddy:changed", run);
    return () => {
      live = false;
      window.removeEventListener("buddy:changed", run);
    };
  }, []);
  return state;
}

/* ------------------------------------------------------------------ profile card */

const NEEDED = ["University and course", "Current semester", "Grade cards or marksheets"];

const CARD = "group rounded-2xl border border-hover bg-surface transition hover:-translate-y-0.5 hover:border-disabled hover:shadow-[0_6px_18px_rgba(0,0,0,0.07)]";

/** Reads a grade sheet and saves its past-semester courses at once, then says what was added. */
function SheetUpload() {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [result, setResult] = useState<SheetResult | null>(null);

  async function scan(file: File) {
    setBusy(true);
    setMessage("Reading your grade sheet. This can take a few minutes.");
    try {
      const r = await api<SheetResult>(
        `/api/me/gradesheet?${new URLSearchParams({ filename: file.name })}`, { method: "POST", body: file });
      setResult(r);
      setMessage("");
      window.dispatchEvent(new Event("buddy:changed"));
    } catch (e) {
      setMessage(e instanceof ApiError && e.detail ? e.detail : "The grade sheet couldn’t be read. Try again.");
    }
    setBusy(false);
  }

  return (
    <>
      <label className={cn("flex h-[38px] cursor-pointer items-center gap-1.5 rounded-full border border-line-strong px-3.5 text-[13px] font-bold text-ink hover:bg-fill has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-accent", busy && "pointer-events-none opacity-60")}>
        <UploadCloud aria-hidden className="size-[17px]" />{busy ? "Reading…" : "Upload academic documents"}
        <input type="file" accept=".pdf,.txt,.csv,.md" disabled={busy} className="sr-only"
          onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void scan(f); }} />
      </label>
      <p role="status" className="w-full text-[13px] text-sub">{message}</p>
      {result && <SheetDialog result={result} onClose={() => setResult(null)} />}
    </>
  );
}

export function StartWhereYouLeftOff({ className }: { className?: string }) {
  return (
    <section aria-labelledby="start-heading" className={cn("flex flex-col gap-2.5", className)}>
      <div className="flex flex-wrap items-baseline gap-x-3">
        <h2 id="start-heading" className="text-xl font-extrabold">Start where you left off</h2>
        <span className="ml-auto text-[13px] text-muted">Unlocks your schedule and goals · about 2 min</span>
      </div>
      <div className={cn(CARD, "grid flex-1 grid-cols-1 gap-5 overflow-hidden p-6 sm:grid-cols-[minmax(0,1fr)_200px]")}>
        <div className="flex min-w-0 flex-col gap-3">
          <p className="max-w-[400px] text-2xl leading-tight font-extrabold text-ink">Share your academics so Polaris can personalize your learning.</p>
          <ul aria-label="What Polaris needs" className="flex flex-wrap gap-1">
            {NEEDED.map((n) => (
              <li key={n} className="flex h-[22px] items-center rounded-full bg-fill px-2 text-[12px] font-semibold whitespace-nowrap text-sub ring-1 ring-line ring-inset">{n}</li>
            ))}
          </ul>
          <div className="mt-auto flex flex-wrap gap-1.5 pt-4">
            <Link href={ROUTES.profile}
              className="flex h-[38px] items-center gap-1.5 rounded-full bg-accent px-3.5 text-[13px] font-bold text-white hover:brightness-95">
              Complete your profile<ArrowRight aria-hidden className="size-4" />
            </Link>
            <SheetUpload />
          </div>
        </div>
        <div aria-hidden className="hidden place-items-center sm:grid">
          <Image src="/images/buddy-mascot.png" alt="" width={168} height={188} className="h-auto w-[168px]" />
        </div>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ welcome card */

export function WelcomeCard({ className }: { className?: string }) {
  return (
    <section aria-labelledby="welcome-heading"
      className={cn("flex min-w-0 flex-col items-center gap-2.5 rounded-2xl border border-[#c9d4ff] bg-surface p-6 text-center shadow-[0_6px_24px_rgba(59,99,251,0.18)]", className)}>
      <Image src="/images/onboarding/welcome-choose-clarity.png" alt="" aria-hidden width={150} height={150} className="h-[140px] w-auto object-contain" />
      <h2 id="welcome-heading" className="text-2xl font-extrabold text-ink">Welcome to {APP_NAME}</h2>
      <p className="max-w-[440px] text-sm text-sub">Add a goal and {ASSISTANT_NAME} builds your plan around it, or explore goal paths first to see where a goal can take you.</p>
      <Link href={ROUTES.addGoal} className="mt-1 flex h-14 w-full items-center justify-center gap-2 rounded-full bg-accent font-bold text-white hover:brightness-95">
        Add a goal<ArrowRight aria-hidden className="size-4" />
      </Link>
      <Link href={`${ROUTES.onboard.aim}?explore=1`} className="flex h-14 w-full items-center justify-center rounded-full border-2 border-accent font-bold text-accent hover:bg-[#e9eeff]">
        Explore goal paths
      </Link>
    </section>
  );
}
