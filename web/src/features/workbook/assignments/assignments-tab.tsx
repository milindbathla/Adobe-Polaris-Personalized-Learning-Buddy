"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Check, Clock } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { Button } from "@/components/ui/button";
import { ComingSoonButton } from "@/components/ui/coming-soon";
import { Drawer } from "@/components/ui/drawer";
import { EmptyState } from "@/components/ui/states";
import { toast } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import { askBuddy } from "@/lib/buddy";
import { cn } from "@/lib/cn";
import { ASSISTANT_NAME } from "@/lib/constants";
import { courseColourOf } from "@/lib/palette";
import type { Assignment, Deliverable } from "@/types/core";
import { Async, countsChanged, dropParam } from "../shared/async";
import { NameDialog } from "../notes/note-dialogs";
import { CardMenu, CountPill, Panel, StackCard, SubjectFilter, tintOf, type Tint } from "../shared/ui";
import type { AssignmentDetail, AssignmentsData, QuizzesData } from "../types";
import type { TabViewProps } from "../workbook";
import { AssignmentBody } from "./assignment-body";
import { CapstoneCard } from "./capstone-card";
import { doneCount, dueLine, percentDone, statusLabel } from "./status";
import { InlineAlert } from "@/components/ui/alert";

type Data = AssignmentsData & { details: Record<string, AssignmentDetail & { description: string; addedBy: string }> };

export function AssignmentsTab({ creating, onCreated }: Pick<TabViewProps, "creating" | "onCreated">) {
  return (
    <>
      {creating && <NewAssignment onDone={onCreated} />}
      <CapstoneCard />
      <Async<Data> path="/api/assignments">
        {(data, setData, retry) => <Assignments data={data} setData={setData} reload={retry} />}
      </Async>
    </>
  );
}

/** WORK-013: a new assignment with its due date and deliverables (one per line). */
function NewAssignment({ onDone }: { onDone: (changed: boolean) => void }) {
  const { data } = useApi<QuizzesData>("/api/quizzes");
  const courses = (data?.courses ?? []).filter((c) => c.code !== "SKILLS");
  const [form, setForm] = useState({ title: "", course: "", due: "", parts: "", description: "" });
  const [pending, setPending] = useState(false);
  const [key] = useState(() => requestKey("asg"));
  async function save() {
    setPending(true);
    try {
      await api("/api/assignments", { method: "POST", body: JSON.stringify({
        title: form.title, courseCode: form.course || undefined, dueAt: new Date(`${form.due}T23:59:00`).toISOString(),
        description: form.description, deliverables: lines, requestKey: key,
      }) });
      toast.success("Assignment added.");
      onDone(true);
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "The assignment couldn’t be added.");
      setPending(false);
    }
  }
  const input = "h-10 rounded-xl border border-line bg-surface px-3 text-sm";
  const lines = form.parts.split("\n").map((x) => x.trim()).filter(Boolean);
  const problem = lines.length > 20 ? `Up to 20 deliverables; you have ${lines.length}.`
    : lines.some((x) => x.length > 120) ? "Keep each deliverable to 120 characters." : "";
  return (
    <Drawer title="Add assignment" subtitle="Saved to your workbook; tick deliverables off as you go." onClose={() => onDone(false)}
      footer={<Button variant="accent" disabled={pending || !form.title.trim() || !form.due || !!problem} onClick={() => void save()}>{pending ? "Adding…" : "Add assignment"}</Button>}>
      <div className="grid gap-3">
        <label className="grid gap-1 text-xs font-bold text-muted">Title
          <input className={input} value={form.title} maxLength={200} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        </label>
        <label className="grid gap-1 text-xs font-bold text-muted">Course
          <select className={input} value={form.course} onChange={(e) => setForm({ ...form, course: e.target.value })}>
            <option value="">Other</option>
            {courses.map((c) => <option key={c.code} value={c.code}>{c.code} · {c.name}</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-xs font-bold text-muted">Due date
          <input type="date" className={input} value={form.due} onChange={(e) => setForm({ ...form, due: e.target.value })} />
        </label>
        <label className="grid gap-1 text-xs font-bold text-muted">Deliverables · one per line
          <textarea rows={4} className="rounded-xl border border-line bg-surface p-3 text-sm" value={form.parts} onChange={(e) => setForm({ ...form, parts: e.target.value })} />
        </label>
        {problem && <p role="alert" className="text-xs text-red">{problem}</p>}
        <label className="grid gap-1 text-xs font-bold text-muted">Notes · optional
          <textarea rows={3} maxLength={4000} className="rounded-xl border border-line bg-surface p-3 text-sm" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </label>
      </div>
    </Drawer>
  );
}

function Assignments({ data, setData, reload }: {
  data: Data;
  setData: (data: Data) => void;
  reload: () => void;
}) {
  const [openId, setOpenId] = useState(useSearchParams().get("open"));
  const [subject, setSubject] = useState("");
  const [renaming, setRenaming] = useState<Assignment | null>(null);
  // a link with ?open= lands on that card
  const linked = useRef(openId);
  useEffect(() => { if (linked.current) document.getElementById(`asg-${linked.current}`)?.scrollIntoView({ block: "nearest" }); }, []);
  const [saveFailed, setSaveFailed] = useState(false);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const submitting = useRef(false);

  if (!data.assignments.length) return <EmptyState title="No course assignments yet" hint="The monthly project is tracked in its own card. Use “Add assignment” for coursework; Polaris can add it too." />;

  function saveDeliverables(id: string, deliverables: Deliverable[]) {
    setData({ ...data, assignments: data.assignments.map((a) => (a.id === id ? { ...a, deliverables } : a)) });
    setSaveFailed(false);
    // One write at a time, so an older list never lands after a newer one.
    queue.current = queue.current
      .then(() => api(`/api/assignments/${id}/deliverables`, { method: "PUT", body: JSON.stringify(deliverables) }))
      // On failure, reload so the screen shows what the server actually holds.
      .catch(() => {
        setSaveFailed(true);
        reload();
      });
  }

  const toggle = (id: string) => {
    if (openId) dropParam("open");
    setOpenId(id === openId ? null : id);
  };
  const isSubmitted = (a: Assignment) => Boolean(a.submittedAt) || a.status === "submitted" || a.status === "graded";
  const shown = data.assignments.filter((a) => !subject || a.courseCode === subject);
  const pending = shown.filter((a) => !isSubmitted(a)).sort((a, b) => a.dueAt.localeCompare(b.dueAt));
  const submitted = shown.filter(isSubmitted).sort((a, b) => (b.submittedAt ?? b.dueAt).localeCompare(a.submittedAt ?? a.dueAt));

  async function submit(id: string) {
    if (submitting.current) return;
    submitting.current = true;
    try {
      await api(`/api/assignments/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ status: "submitted" }) });
      toast.success("Marked as submitted.");
      countsChanged();
      reload();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "It couldn’t be marked as submitted.");
    }
    submitting.current = false;
  }

  async function reopen(a: Assignment) {
    if (submitting.current) return;
    submitting.current = true;
    try {
      await api(`/api/assignments/${encodeURIComponent(a.id)}`, { method: "PATCH", body: JSON.stringify({ status: doneCount(a) ? "in_progress" : "todo" }) });
      toast.success("Reopened.");
      countsChanged();
      reload();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "It couldn’t be reopened.");
    }
    submitting.current = false;
  }

  async function rename(a: Assignment, title: string) {
    try {
      await queue.current; // a deliverable save in flight would change the version underneath
      await api(`/api/assignments/${encodeURIComponent(a.id)}`, { method: "PATCH", body: JSON.stringify({ title }) });
      setRenaming(null);
      reload();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "It couldn’t be renamed.");
      setRenaming(null);
    }
  }

  async function remove(id: string) {
    if (!window.confirm("Remove this assignment? It stays in its history.")) return;
    try {
      await api(`/api/assignments/${encodeURIComponent(id)}`, { method: "DELETE" });
      setOpenId(null);
      dropParam("open");
      countsChanged();
      reload();
    } catch (e) {
      toast.error(e instanceof ApiError && e.detail ? e.detail : "It couldn’t be removed.");
    }
  }

  return (
    <>
      {saveFailed && (
        <InlineAlert tone="error" title="Your last change wasn’t saved">Showing the saved list; try again.</InlineAlert>
      )}
      <SubjectFilter codes={data.assignments.map((a) => a.courseCode)} value={subject} onChange={setSubject} />
      <div className="fade-in isolate grid items-start gap-5 lg:grid-cols-2">
        <Column title="Pending" empty="Nothing pending. You’re all caught up." items={pending} card={card} />
        <Column title="Submitted" empty="Nothing submitted yet." items={submitted} card={card} />
      </div>
      {renaming && (
        <NameDialog heading="Rename assignment" sub={renaming.courseCode} label="Title" initial={renaming.title} action="Save"
          taken={() => false} onSave={(title) => rename(renaming, title)} onClose={() => setRenaming(null)} />
      )}
    </>
  );

  function card(a: Assignment, index: number, count: number) {
    const selected = a.id === openId;
    return (
      <AssignmentCard key={a.id} assignment={a} index={index} last={index === count - 1} selected={selected}
        tint={tintOf(courseColourOf(a.courseCode, data.courses.map((c) => c.code)))} onClick={() => toggle(a.id)}
        onSubmit={() => void submit(a.id)}
        menu={[
          ...(a.status === "graded" ? [] : [isSubmitted(a)
            ? { label: "Mark as not submitted", onClick: () => void reopen(a) }
            : { label: "Mark submitted", onClick: () => void submit(a.id) }]),
          { label: "Rename", onClick: () => setRenaming(a) },
          { label: "Change colour" },
          { label: "Delete assignment", onClick: () => void remove(a.id) },
        ]}
        submitted={isSubmitted(a)}
        body={selected ? (
          <AssignmentBody assignment={a} detail={data.details[a.id] ?? data.detail} saveFailed={saveFailed}
            weekLabel={`Week ${a.week} · ${data.weeks.find((w) => w.n === a.week)?.range}`}
            onChange={(deliverables) => saveDeliverables(a.id, deliverables)} />
        ) : null} />
    );
  }
}

/** One of the board's two stacks. Course colours follow the position in the backend's course list. */
function Column({ title, empty, items, card }: {
  title: string;
  empty: string;
  items: Assignment[];
  card: (a: Assignment, index: number, count: number) => React.ReactNode;
}) {
  return (
    <Panel title={<span className="inline-flex items-baseline gap-2">{title}<span className="self-center"><CountPill>{items.length}</CountPill></span></span>}>
      {!items.length && <p className="px-2 py-6 text-sm text-muted">{empty}</p>}
      {items.map((a, i) => card(a, i, items.length))}
    </Panel>
  );
}

function AssignmentCard({ assignment: a, index, last, tint, selected, submitted, menu, body, onClick, onSubmit }: {
  assignment: Assignment;
  index: number;
  last: boolean;
  tint: Tint;
  selected: boolean;
  submitted: boolean;
  menu: { label: string; onClick?: () => void }[];
  body: React.ReactNode;
  onClick: () => void;
  onSubmit: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const ring = { boxShadow: `inset 0 0 0 1px ${tint.mid}` };
  const pill = "flex h-7 items-center gap-1.5 rounded-full bg-fill pr-2.5 pl-2 text-xs font-bold text-ink";
  const settled = a.status === "graded" || a.status === "submitted";
  return (
    <StackCard index={index} last={last} tint={tint} tab={a.courseCode} selected={selected} onClick={onClick} raised={menuOpen}
      root={{ id: `asg-${a.id}` }}
      label={`Open ${a.shortName}, ${a.title}, ${a.courseCode} week ${a.week}, ${dueLine(a)}, ${statusLabel(a)}, ${doneCount(a)} of ${a.deliverables.length} done`}
      head={
        <div className="mb-2.5 flex min-h-8 flex-wrap items-center gap-2 pr-10">
          <Button variant="secondary" size="sm" onClick={() => askBuddy({ text: `Help me plan “${a.title}” (${a.courseCode}).`, screen: "PLAN", selectedRef: a.id })}>
            <BuddyMark aria-hidden className="size-4" />Get help from {ASSISTANT_NAME}
          </Button>
          {submitted
            ? <ComingSoonButton variant="secondary" size="sm">Analyse performance</ComingSoonButton>
            : <Button variant="secondary" size="sm" onClick={onSubmit}><Check aria-hidden className="size-4" />Mark submitted</Button>}
        </div>
      }
      corner={<CardMenu label={`Assignment options for ${a.title}`} items={menu} onOpenChange={setMenuOpen} className="absolute top-3 right-3.5 z-[3]" />}
      drawer={body}>
      <b className="min-w-0 text-base leading-[1.3] font-bold wrap-anywhere text-ink">{a.title}</b>
      <span className="mt-1.5 flex flex-wrap items-center gap-2">
        <span className={pill} style={ring}><Clock aria-hidden className="size-3.5" />{dueLine(a)}</span>
        <span className={cn(pill, "pl-2.5")} style={ring}>{settled ? statusLabel(a) : `${Math.round(percentDone(a))}% done`}</span>
      </span>
    </StackCard>
  );
}
