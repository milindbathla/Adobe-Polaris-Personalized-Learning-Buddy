"use client";

import { useState } from "react";
import { Drawer } from "@/components/ui/drawer";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { notify } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { ASSISTANT_NAME } from "@/lib/constants";
import { SUPPORT_AREAS } from "@/lib/support";

/** Answers about how the app works. There is no FAQ service, so these are kept here, next to the screens they describe. */
const FAQS: { q: string; a: string }[] = [
  { q: `How does ${ASSISTANT_NAME} build my plan?`,
    a: "From your goal, your programme's curriculum and your quiz results. The courses and study weeks are worked out by the planner, which checks them against the degree rules (credits, prerequisites) before anything is saved. Ask Polaris \"Why is my plan like this?\" for the reasons." },
  { q: "Why can't I choose my degree during sign up?",
    a: "Polaris can only plan for programmes whose curriculum is in its course data: the B.Tech and B.S. programmes in the list. A course outside that list can't get a plan yet." },
  { q: "How are my skill levels worked out?",
    a: "From your quiz answers. Each answer updates your level in the skills that question tests; the Progress screen shows the result and where the gaps are." },
  { q: "How do I move or skip a study block?",
    a: "Open it on the Timeline and change its date, or tell Polaris (\"move my study block to Saturday\"). Polaris makes small changes straight away and lets you undo them; it asks first for bigger ones, like changing your goal." },
  { q: `What does ${ASSISTANT_NAME} remember about me?`,
    a: "Your goal, study times, preferences and things you've told it. You can see, correct or delete each one under Profile > What Polaris knows." },
  { q: "Where is my data kept?",
    a: "In Polaris's own database and files. Your messages to Polaris go to an AI model to be answered, and PDFs you upload may be read by an outside service. Settings > Privacy control has the details." },
  { q: `Why is ${ASSISTANT_NAME} sometimes slow?`,
    a: "Replies wait for the AI model provider. When it's busy, Polaris says so and keeps your message so you can try again." },
  { q: "Where do the theme and text size settings apply?",
    a: "Everywhere in the app except log in, sign up and onboarding, which always use the light theme. They're remembered in this browser." },
];

export function FaqDrawer({ onClose }: { onClose: () => void }) {
  const [open, setOpen] = useState<number | null>(0);
  return (
    <Drawer variant="panel" title="FAQs" subtitle="Common questions about Polaris" onClose={onClose}>
      <ul className="grid gap-1">
        {FAQS.map((f, i) => (
          <li key={f.q} className="rounded-xl border border-line">
            <button type="button" aria-expanded={open === i} onClick={() => setOpen(open === i ? null : i)} data-no-motion
              className="flex w-full items-center gap-3 px-4 py-3 text-left text-sm font-bold text-ink">
              <span className="mr-auto">{f.q}</span>
              <span aria-hidden className="text-muted">{open === i ? "−" : "+"}</span>
            </button>
            {open === i && <p className="px-4 pb-3.5 text-[13.5px] leading-relaxed text-sub">{f.a}</p>}
          </li>
        ))}
      </ul>
    </Drawer>
  );
}

interface Sent { id: string; at: string; kind: "issue" | "feedback"; area?: string; rating?: number; text: string }

const when = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const FIELD = "w-full rounded-[10px] border border-line-strong bg-surface px-3 text-sm text-text outline-none focus:border-[#2f5bea]";

/** Report an issue or share feedback. Saved by the web app only (/api/support): no backend service takes these. */
export function SupportFormDrawer({ kind, onClose }: { kind: "issue" | "feedback"; onClose: () => void }) {
  const issue = kind === "issue";
  const sent = useApi<Sent[]>("/api/support");
  const [area, setArea] = useState(SUPPORT_AREAS[0]);
  const [rating, setRating] = useState(0);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const mine = (sent.data ?? []).filter((s) => s.kind === kind);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      await api("/api/support", { method: "POST", body: JSON.stringify({ kind, text, ...(issue ? { area } : { rating: rating || undefined }) }) });
      notify(issue ? "Thanks, your report is saved." : "Thanks for the feedback.");
      setText("");
      setRating(0);
      sent.retry();
    } catch (err) {
      notify(err instanceof ApiError && err.detail ? err.detail : "That didn't save. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Drawer title={issue ? "Report an issue" : "Share feedback"}
      subtitle={issue ? "Tell us what went wrong and where" : "What's working, and what would make Polaris better"} onClose={onClose}>
      <form onSubmit={submit} className="grid gap-4">
        {issue ? (
          <label className="grid gap-1.5 text-sm font-bold text-ink">Where did it happen?
            <select value={area} onChange={(e) => setArea(e.target.value)} className={cn(FIELD, "h-10 font-semibold")}>
              {SUPPORT_AREAS.map((a) => <option key={a}>{a}</option>)}
            </select>
          </label>
        ) : (
          <fieldset className="grid gap-1.5">
            <legend className="mb-1.5 text-sm font-bold text-ink">How is Polaris working for you? <span className="font-normal text-muted">(optional)</span></legend>
            <div role="radiogroup" aria-label="Rating" className="flex gap-2">
              {[1, 2, 3, 4, 5].map((n) => (
                <button key={n} type="button" role="radio" aria-checked={rating === n} aria-label={`${n} out of 5`} data-no-motion
                  onClick={() => setRating(rating === n ? 0 : n)}
                  className={cn("size-10 rounded-full border text-sm font-bold", rating >= n ? "border-ink bg-ink text-white" : "border-line-strong text-sub hover:bg-fill")}>
                  {n}
                </button>
              ))}
            </div>
          </fieldset>
        )}
        <label className="grid gap-1.5 text-sm font-bold text-ink">{issue ? "What happened?" : "Your feedback"}
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={5} maxLength={2000} required minLength={5}
            placeholder={issue ? "What you did, what you expected, and what you saw instead" : "Anything you'd like to tell us"}
            className={cn(FIELD, "resize-y py-2.5 font-normal")} />
        </label>
        <p className="text-xs text-muted">Saved on the machine running Polaris, with your student ID. It isn&rsquo;t sent anywhere else.</p>
        <button type="submit" disabled={busy || text.trim().length < 5}
          className="h-10 justify-self-start rounded-full bg-ink px-5 text-sm font-bold text-white disabled:opacity-40">
          {busy ? "Saving…" : issue ? "Send report" : "Send feedback"}
        </button>
      </form>

      <section aria-labelledby="sent-heading" className="mt-7 grid gap-2">
        <h3 id="sent-heading" className="text-sm font-bold text-ink">{issue ? "Your reports" : "Your feedback"}</h3>
        {sent.error ? <ErrorState message={sent.error} onRetry={sent.retry} />
          : !sent.data ? <LoadingState label="Loading" />
          : !mine.length ? <EmptyState title={issue ? "No reports yet" : "No feedback yet"} />
          : (
            <ul className="grid gap-2">
              {mine.map((s) => (
                <li key={s.id} className="rounded-xl border border-line px-4 py-3">
                  <p className="text-xs text-muted">{[s.area, s.rating ? `${s.rating}/5` : null, when.format(new Date(s.at))].filter(Boolean).join(" · ")}</p>
                  <p className="mt-1 text-[13.5px] whitespace-pre-line text-text">{s.text}</p>
                </li>
              ))}
            </ul>
          )}
      </section>
    </Drawer>
  );
}
