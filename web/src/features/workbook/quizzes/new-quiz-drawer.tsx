"use client";

import { BookOpen, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Drawer } from "@/components/ui/drawer";
import { InlineAlert } from "@/components/ui/alert";
import { LoadingState } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import type { TopicHit } from "@/app/api/quizzes/topics/route";

const LEGEND = "mb-2 text-[12px] font-bold tracking-widest text-muted uppercase";

/** WORK-021 "+ New quiz": the student types a topic, picks the matching syllabus topic from the knowledge base, then
 *  an optional title and due date. The quiz is written on exactly that topic
 *  and saved to the Quizzes tab; its questions start being written straight away, in the background. */
export function NewQuizDrawer({ onClose, onCreated }: { onClose: () => void; onCreated?: () => void }) {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<TopicHit | null>(null);
  const results = useApi<{ hits: TopicHit[] }>(search.length >= 2 ? `/api/quizzes/topics?q=${encodeURIComponent(search)}` : null);
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const [pending, setPending] = useState(false);
  const [key] = useState(() => requestKey("quiz"));

  useEffect(() => {
    const t = setTimeout(() => setSearch(query.trim()), 300);
    return () => clearTimeout(t);
  }, [query]);

  async function create(takeNow: boolean) {
    if (!picked || pending) return;
    if (due && due < new Date().toLocaleDateString("en-CA")) return toast.error("The due date has passed.");
    setPending(true);
    try {
      const dueAt = due ? new Date(`${due}T23:59:00`).toISOString().replace("Z", "+00:00") : undefined;
      const r = await api<{ quizId: string }>("/api/quizzes", { method: "POST",
        body: JSON.stringify({ courseCode: picked.course_code, skillId: picked.skill_id, topic: picked.topic || undefined,
          title: title.trim() || undefined, dueAt, requestKey: key }) });
      onCreated?.();
      if (takeNow) router.push(ROUTES.quiz(r.quizId));
      else {
        toast.success("Quiz added to your Quizzes tab.");
        onClose();
      }
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The quiz couldn’t be created.");
      setPending(false);
    }
  }

  return (
    <Drawer title="New quiz" subtitle="Type a topic, pick it from your syllabus, choose the kind of question." onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap justify-end gap-2">
          <Button variant="secondary" disabled={pending || !picked} onClick={() => void create(false)}>Save for later</Button>
          <Button disabled={pending || !picked} onClick={() => void create(true)}>{pending ? "Creating…" : "Take it now"}</Button>
        </div>
      }>
          <div className="grid gap-5">
            <div className="grid gap-2">
              <label htmlFor="quiz-topic" className={LEGEND}>Topic</label>
              {picked ? (
                <div className="flex items-start gap-3 rounded-xl border-2 border-text bg-surface p-3">
                  <BookOpen aria-hidden className="mt-0.5 size-4 shrink-0 text-sub" />
                  <span className="grid min-w-0 flex-1 gap-0.5">
                    <b className="text-sm text-ink">{picked.topic || `Whole course: ${picked.course_title}`}</b>
                    <span className="text-xs text-muted">{picked.course_code} · {picked.course_title} · builds {picked.skill_name}</span>
                  </span>
                  <button type="button" onClick={() => setPicked(null)} className="text-xs font-bold text-sub underline">Change</button>
                </div>
              ) : (
                <>
                  <span className="flex h-11 items-center gap-2 rounded-xl border border-line bg-surface px-3 focus-within:border-text">
                    <Search aria-hidden className="size-4 text-muted" />
                    <input id="quiz-topic" autoFocus autoComplete="off" value={query} onChange={(e) => setQuery(e.target.value)} maxLength={120}
                      placeholder="e.g. heat exchangers, distillation, Laplace transforms" className="min-w-0 flex-1 bg-transparent text-sm outline-none" />
                  </span>
                  {search.length >= 2 && (
                    results.error ? <InlineAlert tone="error">{results.error}</InlineAlert>
                      : !results.data ? <LoadingState label="Searching topics" />
                      : !results.data.hits.length ? (
                        <InlineAlert tone="info" title={`No syllabus topic matches “${search}”`}>
                          Try a shorter or more common word (e.g. “thermodynamics” instead of a formula name).
                        </InlineAlert>
                      ) : (
                        <ul role="listbox" aria-label="Matching topics" className="grid max-h-72 gap-1.5 overflow-y-auto">
                          {results.data.hits.map((h) => (
                            <li key={`${h.course_code}:${h.topic}`}>
                              <button type="button" role="option" aria-selected={false} onClick={() => setPicked(h)}
                                className="flex w-full items-start gap-3 rounded-xl border border-line bg-surface p-3 text-left hover:border-faint hover:bg-fill">
                                <span className="grid min-w-0 flex-1 gap-0.5">
                                  <b className="text-sm text-ink">{h.topic || `Whole course: ${h.course_title}`}</b>
                                  <span className="text-xs text-muted">{h.course_code} · {h.course_title} · {h.skill_name}</span>
                                </span>
                                {h.yours && <span className="shrink-0 rounded-full bg-fill px-2 py-0.5 text-[12px] font-bold text-sub">Your course</span>}
                              </button>
                            </li>
                          ))}
                        </ul>
                      )
                  )}
                </>
              )}
            </div>
            <label className="grid gap-1">
              <span className={LEGEND}>Title · optional</span>
              <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} placeholder="e.g. Week 12 revision"
                className="h-10 rounded-xl border border-line bg-surface px-3 text-sm" />
            </label>
            <label className="grid gap-1">
              <span className={LEGEND}>Due · optional</span>
              <input type="date" min={new Date().toLocaleDateString("en-CA")} value={due} onChange={(e) => setDue(e.target.value)} className="h-10 rounded-xl border border-line bg-surface px-3 text-sm" />
            </label>
          </div>
    </Drawer>
  );
}
