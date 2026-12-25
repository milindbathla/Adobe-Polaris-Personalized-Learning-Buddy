"use client";

import { useMemo, useState } from "react";
import { notify } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";
import type { PlanItem } from "../types";

type Action = "done" | "remove" | "restore";

const FIXED = "Only Polaris's study items can be changed here. Courses follow the rulebook and your academic record; ask Polaris to change them.";

/** Removals are undoable (the planner un-rejects the item); "done" is not: the backend only adds to completed items. */
interface History {
  past: string[];
  future: string[];
}

/**
 * Plan edits are planner commands (R03/R04), not local state: each one changes the student's preferences, the planner
 * replans, and the screen reloads the new plan version. Only recommended study items (those with a refId) can be
 * changed; courses come from the rulebook and the academic record.
 */
export function usePlanHistory(fetched: PlanItem[] | undefined, reload: () => void) {
  const [history, setHistory] = useState<History>({ past: [], future: [] });
  const [pending, setPending] = useState(false);
  // Steps marked done here show as done at once; the planner's replan arrives later and agrees with them.
  const [doneIds, setDoneIds] = useState<ReadonlySet<string>>(new Set());
  const items = useMemo(
    () => (fetched ?? []).map((i) => (doneIds.has(i.id) && i.progress !== 100 ? { ...i, progress: 100 } : i)),
    [fetched, doneIds],
  );

  async function run(action: Action, refId: string, label: string, quiet = false) {
    setPending(true);
    try {
      const r = await api<{ version: number | null; explanations: string[]; replanning?: boolean }>("/api/roadmap/items", {
        method: "POST", body: JSON.stringify({ action, refId }),
      });
      if (r.replanning) {
        // sent, and the planner is still working: a read made now would only wait for it and fail
        if (!quiet) notify(`${label} Polaris is still replanning. Refresh in a minute to see it.`);
        setTimeout(reload, 60_000);
        return true;
      }
      if (!quiet) notify(`${label}${r.version ? ` Plan v${r.version}.` : ""}${r.explanations[0] ? ` ${r.explanations[0]}` : ""}`);
      reload();
      return true;
    } catch (e) {
      notify(e instanceof ApiError ? e.detail || e.message : "Couldn't reach the planner.");
      return false;
    } finally {
      setPending(false);
    }
  }

  const find = (id: string) => items.find((i) => i.id === id);

  return {
    items,
    /** Re-read the plan after a change made elsewhere (a study block moved on the calendar). */
    reload,
    pending,
    canUndo: history.past.length > 0 && !pending,
    canRedo: history.future.length > 0 && !pending,
    canChange: (item: PlanItem) => Boolean(item.refId) && !pending,
    undo: async () => {
      const ref = history.past[history.past.length - 1];
      if (ref && await run("restore", ref, "Brought it back.")) setHistory((h) => ({ past: h.past.slice(0, -1), future: [ref, ...h.future] }));
    },
    redo: async () => {
      const ref = history.future[0];
      if (ref && await run("remove", ref, "Removed again.")) setHistory((h) => ({ past: [...h.past, ref], future: h.future.slice(1) }));
    },
    markDone: (id: string) => {
      const item = find(id);
      if (!item?.refId) return notify(FIXED);
      setDoneIds((s) => new Set(s).add(id));
      void run("done", item.refId, "", true).then((ok) => {
        if (ok) return;
        setDoneIds((s) => { const next = new Set(s); next.delete(id); return next; });
      });
    },
    remove: async (id: string) => {
      const item = find(id);
      if (!item?.refId) return notify(FIXED);
      if (await run("remove", item.refId, `Removed “${item.title}”. Use Undo to bring it back.`)) {
        setHistory((h) => ({ past: [...h.past, item.refId!], future: [] }));
      }
    },
    /** The planner never proposes unaccepted items, so there is nothing to accept; kept for the suggestion card. */
    accept: (id: string) => notify(`“${find(id)?.title ?? "This item"}” is already in your plan.`),
  };
}

export type PlanHistory = ReturnType<typeof usePlanHistory>;
