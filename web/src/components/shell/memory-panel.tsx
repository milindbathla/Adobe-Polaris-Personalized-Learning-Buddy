"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { notify, toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";

/** One "What Buddy knows" item (the orchestrator's memory panel). */
export interface MemoryItem { ref: string; group: string; text: string; quote: string | null; saidOn: string | null; status: string; certainty: string | null; actions: string[] }

const GROUPS: Record<string, string> = {
  GOALS: "Goals", PLANS: "Plans", PREFERENCES: "Preferences", WAITING: "Waiting for you to confirm",
  HOW_YOU_LEARN: "How you learn", SHOWN: "What your results show", STEADINESS: "Steadiness", CONVERSATIONS: "Conversations",
};
const ACTION_LABEL: Record<string, string> = {
  CONFIRM: "That's right", NOT_TRUE: "Not true", DELETE: "Forget this", RECHECK: "Check again", EDIT: "Correct", DISPUTE: "Dispute",
};

/** The "What Buddy knows" panel (the orchestrator's memory panel): what Buddy remembers, with its actions. */
export function MemoryPanel() {
  const mem = useApi<MemoryItem[]>("/api/memory");
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState<{ ref: string; text: string } | null>(null);

  async function act(item: MemoryItem, action: string, newValue?: string) {
    if (action === "EDIT" && newValue === undefined) return setEditing({ ref: item.ref, text: item.text });
    setBusy(item.ref);
    try {
      const r = await api<{ text: string }>("/api/memory/action", { method: "POST", body: JSON.stringify({ action, ref: item.ref, newValue }) });
      notify(r.text);
      setEditing(null);
      mem.retry();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "Couldn't update that. Try again.");
    } finally {
      setBusy("");
    }
  }

  const groups: [string, MemoryItem[]][] = [];
  for (const i of mem.data ?? []) {
    const g = groups.find(([k]) => k === i.group);
    if (g) g[1].push(i);
    else groups.push([i.group, [i]]);
  }
  return (
    <section className="grid gap-3">
      <div>
        <h3 className="text-lg font-extrabold text-ink">What Polaris knows</h3>
        <p className="text-[13px] text-muted">From your results and what you told Polaris. Correct anything that&rsquo;s wrong.</p>
      </div>
      {mem.error ? <ErrorState message={mem.error} onRetry={mem.retry} />
        : !mem.data ? <LoadingState label="Loading what Polaris knows" />
        : !mem.data.length ? <EmptyState title="Nothing yet" hint="Polaris remembers what you tell it in chat." />
        : groups.map(([group, items]) => (
          <div key={group} className="grid gap-2">
            <h4 className="text-xs font-extrabold tracking-wide text-muted uppercase">{GROUPS[group] ?? group}</h4>
            <ul className="grid gap-2">
              {items.map((i) => (
                <li key={i.ref} className="grid gap-2 rounded-xl border border-line px-3.5 py-3">
                  <p className="text-sm text-ink">{i.text}</p>
                  {i.quote && <p className="text-xs text-muted">You said: “{i.quote}”</p>}
                  {editing?.ref === i.ref ? (
                    <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void act(i, "EDIT", editing.text); }}>
                      <input aria-label="Corrected text" value={editing.text} onChange={(e) => setEditing({ ref: i.ref, text: e.target.value })}
                        className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 text-sm" />
                      <Button size="sm" type="submit" disabled={busy === i.ref}>Save</Button>
                      <Button size="sm" variant="secondary" onClick={() => setEditing(null)}>Cancel</Button>
                    </form>
                  ) : i.actions.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {i.actions.filter((a) => ACTION_LABEL[a]).map((a) => (
                        <Button key={a} size="sm" variant="secondary" className="border!" disabled={busy === i.ref} onClick={() => void act(i, a)}>
                          {ACTION_LABEL[a]}
                        </Button>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
    </section>
  );
}
