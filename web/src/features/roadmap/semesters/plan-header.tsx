"use client";

import { Plus, Target } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { BANNER } from "@/components/shell/banner";
import { ROUTES } from "@/lib/constants";
import { AddGoalDialog } from "./add-goal-dialog";
import { PILL } from "./shared";

export function PlanHeader({ title, goal, addGoal, showPast, hasPast, onJump, onTogglePast, children }: {
  title: string;
  goal?: string;
  /** Arrived from the dashboard's "Add goal": the box is open. */
  addGoal: boolean;
  showPast: boolean;
  hasPast: boolean;
  onJump: () => void;
  onTogglePast: () => void;
  /** Status message and the edit buttons. */
  children: React.ReactNode;
}) {
  const [adding, setAdding] = useState(addGoal);
  const router = useRouter();

  function closeAdd() {
    setAdding(false);
    if (addGoal) router.replace(ROUTES.roadmap, { scroll: false }); // so a reload doesn't open the box again
  }

  return (
    <header style={BANNER} data-banner className="top-16 z-10 -mx-8 -mt-7 flex flex-wrap items-center gap-3 border-b border-line px-8 pt-7 pb-2 md:sticky">
      <h1 className="mr-3 text-[32px] leading-[1.1] font-extrabold tracking-[-0.02em] text-ink">{title}</h1>
      {goal && (
        <span className="mr-1 flex items-center gap-2 text-sm text-muted">
          <span className="font-semibold">Goal</span>
          <b className="max-w-80 truncate rounded-full border border-line-strong bg-surface px-3 py-1 text-ink">{goal}</b>
        </span>
      )}
      <button type="button" onClick={onJump} className={PILL}><Target aria-hidden className="size-4" />Jump to current</button>
      {hasPast && <button type="button" onClick={onTogglePast} aria-pressed={showPast} className={PILL}>{showPast ? "Hide past" : "Show past"}</button>}
      <button type="button" aria-haspopup="dialog" onClick={() => setAdding(true)} className={PILL}><Plus aria-hidden className="size-4" />Add short-term goal</button>
      {adding && <AddGoalDialog goal={goal} onClose={closeAdd} />}
      <div className="ml-auto flex flex-wrap items-center justify-end gap-2">{children}</div>
    </header>
  );
}
