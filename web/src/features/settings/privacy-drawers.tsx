"use client";

import { useState } from "react";
import { MemoryPanel } from "@/components/shell/memory-panel";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { clearChats } from "@/features/ask-buddy/store";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import type { User } from "@/types/core";

/** What is connected right now, asked from the backend (/api/integrations). */
export function IntegrationsDrawer({ onClose }: { onClose: () => void }) {
  const state = useApi<{ ai: string | null }>("/api/integrations");
  return (
    <Drawer variant="panel" title="Third party integrations" subtitle="Outside services linked to Polaris" onClose={onClose}>
      {state.error ? <ErrorState message={state.error} onRetry={state.retry} />
        : !state.data ? <LoadingState label="Checking connections" />
        : (
          <div className="grid gap-4">
            <div className="rounded-xl border border-line px-4 py-3">
              <p className="text-sm font-bold text-ink">AI model</p>
              <p className="mt-1 text-[13px] text-sub">{state.data.ai ? `Set up (${state.data.ai}). It writes Polaris's replies, so Polaris needs it to work well.` : "Not set up."}</p>
            </div>
            <p className="text-[13px] text-muted">No other account, such as a calendar or drive, can be linked to Polaris yet, so there is nothing to disconnect.</p>
          </div>
        )}
    </Drawer>
  );
}

/** What Buddy learned, with the backend's own actions to correct or remove each item, and its export. */
export function AiDataDrawer({ onClose }: { onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  async function download() {
    setBusy(true);
    try {
      const data = await api<unknown>("/api/memory/export");
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = "what-buddy-knows.json";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The download failed. Try again.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Drawer title="AI data usage" subtitle="See, correct or remove what Polaris uses to personalise your plan" onClose={onClose}
      footer={<Button variant="secondary" disabled={busy} onClick={() => void download()}>{busy ? "Preparing…" : "Download my data"}</Button>}>
      <MemoryPanel />
      <ForgetChats />
    </Drawer>
  );
}

const FORGET_PHRASE = "FORGET MY CHATS";

/** Erasing the chat log cannot be undone, so the phrase has to be typed, not tapped. */
function ForgetChats() {
  const me = useApi<User>("/api/me").data;
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  async function forget() {
    if (!me) return;
    setBusy(true);
    try {
      await api("/api/chat/forget", { method: "POST", body: JSON.stringify({ confirm: typed }) });
      clearChats(me.studentId);
      setTyped("");
      toast.success("Your chats were deleted.");
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "Your chats couldn’t be deleted.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="mt-6 grid gap-2 border-t border-line pt-4" onSubmit={(e) => { e.preventDefault(); if (typed === FORGET_PHRASE && !busy) void forget(); }}>
      <p className="text-sm font-bold text-ink">Delete my chats</p>
      <p className="text-[13px] text-sub">Removes every conversation with Polaris. This can’t be undone. Your plan, calendar and what Polaris remembers stay.</p>
      <label className="grid gap-1 text-xs font-bold text-muted">Type {FORGET_PHRASE} to confirm
        <input className="h-10 rounded-xl border border-line bg-surface px-3 text-sm" value={typed} autoComplete="off" onChange={(e) => setTyped(e.target.value)} />
      </label>
      <Button type="submit" variant="secondary" className="justify-self-start" disabled={typed !== FORGET_PHRASE || busy || !me}>{busy ? "Deleting…" : "Delete my chats"}</Button>
    </form>
  );
}

/** Each line describes what the code does; change it when the code changes. */
const POLICY: [string, string][] = [
  ["What Polaris stores", "Your sign up details, courses, goal, plan, quiz results, calendar, notes, uploaded PDFs, chats, and what Polaris remembers from them."],
  ["What goes to an AI model", "Your messages to Polaris, and the parts of your plan and notes needed to answer. PDFs you upload may be read by an outside text-reading service."],
  ["Your voice", "Recordings are turned into text by Polaris's own voice service and aren't saved."],
  ["Usage tracking", "Polaris saves some usage events in its own database, with your student ID: when you open the app, when Ask Polaris is shown or opened, your quiz ratings, how a quiz changed your skill levels. There are no advertising or third-party analytics trackers."],
  ["Cookies and browser storage", "One cookie keeps you signed in. Your settings and some drafts stay in this browser."],
  ["Your choices", "Turn the microphone or file access off here. Under AI data usage you can see, correct, remove or download what Polaris remembers, and delete your chats."],
];

export function PolicyDrawer({ onClose }: { onClose: () => void }) {
  return (
    <Drawer title="Privacy policy" subtitle="How this prototype handles your data" onClose={onClose}>
      <dl className="grid gap-4">
        {POLICY.map(([t, d]) => (
          <div key={t}><dt className="text-sm font-bold text-ink">{t}</dt><dd className="mt-1 text-[13.5px] leading-relaxed text-sub">{d}</dd></div>
        ))}
      </dl>
      <p className="mt-6 text-xs text-muted">This is a plain summary for the prototype, not a legal document.</p>
    </Drawer>
  );
}
