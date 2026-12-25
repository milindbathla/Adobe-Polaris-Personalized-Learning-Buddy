"use client";

import { ToggleLabel } from "@/components/ui/toggle-label";
import { ArrowRightLeft, ArrowUp, CircleDot, Pencil, Plus, Sparkles, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useTopicChecks } from "@/features/course/topic-checks";
import { notify } from "@/components/ui/toast";
import { useApi } from "@/hooks/use-api";
import { api, ApiError, requestKey } from "@/lib/api";
import { askBuddy } from "@/lib/buddy";
import { ROUTES } from "@/lib/constants";
import type { RegistrationChange } from "@/server/backend/registration";
import { CurrentCourses } from "@/features/courses/current-courses";
import { Loaded } from "./loaded";
import { usePlanHistory } from "./plan/use-plan-history";
import { useShowPast } from "./plan/use-show-past";
import { MissingSemesters } from "./semesters/missing-semesters";
import { CourseAdder } from "./semesters/course-adder";
import { DetailCard } from "./semesters/detail-panel";
import { GoalsOverview } from "./semesters/overview";
import { PlanHeader } from "./semesters/plan-header";
import { SemesterCard, type Selection } from "./semesters/semester-card";
import { DARK, PILL, ROW, skillsFrom } from "./semesters/shared";
import { SkillSuggestionList } from "./semesters/skill-suggestions";
import type { Plan, PlanCard, SemesterPlan, SkillSuggestion, SkillSuggestions } from "./types";

const register = (courses: string[], commit: boolean) =>
  api<RegistrationChange>("/api/courses/registration", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ courses, commit }) });

type Status = { kind: "ok" | "error"; text: string; undo?: string[]; planUnchanged?: boolean };

/** Puts a semester just under the page header, whose height changes as its controls wrap. */
function scrollToSemester(number: number | undefined, behavior: ScrollBehavior = "auto") {
  const card = document.getElementById(`semester-${number}`);
  const header = document.querySelector("header[data-banner]");
  if (!card) return;
  if (!header || getComputedStyle(header).position !== "sticky") return card.scrollIntoView({ block: "start", behavior });
  const under = parseFloat(getComputedStyle(header).top) + header.getBoundingClientRect().height + 12;
  window.scrollTo({ top: card.getBoundingClientRect().top + window.scrollY - under, behavior });
}

/** `editCourses`: the dashboard's "Add or drop courses" lands here, already editing this semester. */
export function RoadmapScreen({ editCourses = false, addGoal = false }: { editCourses?: boolean; addGoal?: boolean }) {
  const router = useRouter();
  const plan = useApi<SemesterPlan>("/api/roadmap/semesters");
  const study = useApi<Plan>("/api/roadmap");
  const history = usePlanHistory(study.data?.items, study.retry);
  const checks = useTopicChecks();
  const [showPast, togglePast] = useShowPast();
  const [selected, setSelected] = useState<Selection | null>(null);
  const [editing, setEditing] = useState(editCourses);
  // the timeline is the Goals page; "Full goals" (and editing) is the list of every semester
  const [full, setFull] = useState(editCourses);
  const [pick, setPick] = useState<number>();
  const [ask, setAsk] = useState("");
  const [draft, setDraft] = useState<PlanCard[] | null>(null);
  const [preview, setPreview] = useState<RegistrationChange | null>(null);
  const [busy, setBusy] = useState(false);
  async function planCourses() {
    setBusy(true);
    try {
      await api("/api/roadmap/plan", { method: "POST" });
      window.dispatchEvent(new Event("buddy:changed"));
    } catch (e) {
      notify(e instanceof ApiError && e.detail ? e.detail : "Couldn’t plan your courses.");
    }
    setBusy(false);
  }
  const [status, setStatus] = useState<Status | null>(null);
  const suggested = useApi<SkillSuggestions>(editing ? "/api/roadmap/skills" : null);
  const [added, setAdded] = useState<SkillSuggestion[]>([]);
  const [removed, setRemoved] = useState<{ id: string; title: string }[]>([]);
  const [adding, setAdding] = useState(false);
  const [finishBy, setFinishBy] = useState("");
  const saveKey = useRef(""); // one per skills save, kept for a retry
  const today = new Date().toLocaleDateString("en-CA");

  const data = plan.data;
  const current = data?.semesters.find((s) => s.state === "now");
  const courses = draft ?? current?.courses ?? [];
  const codes = (list: PlanCard[]) => list.map((c) => c.code);
  // courses shown from the plan are not registered, so saving them as they are is a change
  const registered = current && !current.unregistered ? current.courses : [];
  const changed = !!current && codes(courses).join() !== codes(registered).join();
  const allSkills = skillsFrom(history.items);
  const skills = allSkills.filter((k) => !removed.some((r) => r.id === k.id));
  const skillsChanged = added.length > 0 || removed.length > 0;
  // what is offered: not already picked in this edit
  const offered = suggested.data?.suggestions.filter((s) => !added.some((a) => a.skill_id === s.skill_id));
  const add = (s: SkillSuggestion) => setAdded((list) => [...list, s]);
  const removeSkill = (id: string, title: string) => { setRemoved((list) => [...list, { id, title }]); setSelected(null); };

  function stop() {
    setEditing(false);
    setDraft(null);
    setPreview(null);
    setAdded([]);
    setRemoved([]);
    setAdding(false);
    setFinishBy("");
    saveKey.current = "";
    setSelected(null);
    if (editCourses) router.replace(ROUTES.roadmap);
  }

  function edit(next: PlanCard[]) {
    setDraft(next);
    setPreview(null);
    setStatus(null);
  }

  /** Added skills become a goal with a finish-by date; removed ones are excluded. Skill rows are "s:<skill id>". */
  async function saveSkills() {
    if (!skillsChanged) return null;
    saveKey.current ||= requestKey("goals");
    const saved = await api<{ planUpdated: boolean; replanning: boolean }>("/api/roadmap/skills", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ add: added.map((s) => s.skill_id), remove: removed.map((r) => r.id.slice(2)), targetDate: finishBy || undefined, saveKey: saveKey.current }) });
    saveKey.current = "";
    setAdded([]);
    setRemoved([]);
    setFinishBy("");
    study.retry();
    window.dispatchEvent(new Event("buddy:changed"));
    return saved;
  }

  /** Added skills need a finish-by date before anything is saved. */
  function dateMissing() {
    if (!added.length || (finishBy && finishBy >= today)) return false;
    setStatus({ kind: "error", text: "Pick a finish-by date for the added skills, today or later." });
    return true;
  }

  async function confirm() {
    if (dateMissing()) return;
    // a skills-only edit does not also register courses the student has not touched
    if (changed && (draft || !skillsChanged)) return void send(codes(courses), false);
    setBusy(true);
    setStatus(null);
    try {
      const saved = await saveSkills();
      stop();
      if (saved) {
        const text = saved.planUpdated ? "Skills saved" : saved.replanning ? "Skills saved. The weekly plan is still being rebuilt" : "Skills saved, but the weekly plan could not be rebuilt";
        setStatus({ kind: saved.planUpdated || saved.replanning ? "ok" : "error", text, planUnchanged: !saved.planUpdated });
      }
    } catch (e) {
      setStatus({ kind: "error", text: e instanceof ApiError && e.detail ? e.detail : "That didn’t work. Try again." });
    } finally {
      setBusy(false);
    }
  }

  /** Preview first (nothing saved); commit saves the registration and replans. */
  async function send(list: string[], commit: boolean, undo?: string[]) {
    if (commit && dateMissing()) return;
    setBusy(true);
    setStatus(null);
    try {
      if (commit) await saveSkills();
      const r = await register(list, commit);
      if (!r.valid || (commit && !r.committed)) {
        setPreview(null);
        setStatus({ kind: "error", text: `Not saved: ${r.issues.join("; ") || "it would break a programme rule"}` });
      } else if (!commit) {
        setPreview(r);
      } else {
        stop();
        setStatus({ kind: "ok", text: r.planUnchanged ? "Courses saved. Timeline not updated" : "Changes saved", undo, planUnchanged: r.planUnchanged });
        plan.retry();
        study.retry();
        window.dispatchEvent(new Event("buddy:changed"));
      }
    } catch (e) {
      setStatus({ kind: "error", text: e instanceof ApiError && e.detail ? e.detail : "That didn’t work. Try again." });
    } finally {
      setBusy(false);
    }
  }

  /** The card over a course or skill row; skills get the edit actions while editing. */
  const detail = (d: SemesterPlan, sel: Selection) => {
    const skill = sel.kind === "skill" && editing ? allSkills.find((k) => k.id === sel.id) : undefined;
    return (
      <DetailCard selection={sel} semesters={d.semesters} skills={allSkills} checks={checks} history={history}
        extra={skill && (
          <>
            <button type="button" className={`${PILL} self-end text-[#a8231b]!`} onClick={() => removeSkill(skill.id, skill.title)}><Trash2 aria-hidden className="size-4" />Remove skill</button>
            <SkillSuggestionList list={offered} error={suggested.error} onAdd={add} onReplace={(s) => { removeSkill(skill.id, skill.title); add(s); }} />
          </>
        )} />
    );
  };

  const jump = () => { const here = data?.semesters.find((s) => s.here); setPick(here?.number); scrollToSemester(here?.number, window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"); };

  // As on the board, the page opens at this semester; the past is a scroll up.
  const placed = useRef(false);
  useEffect(() => {
    if (placed.current || !current || !full) return;
    placed.current = true;
    scrollToSemester(current.number);
  }, [current, full]);

  return (
    <div className="rise flex min-w-0 flex-col">
      <PlanHeader title={editing ? "Editing goal plan" : "Goals"} goal={data?.goal} addGoal={addGoal} showPast={showPast} onJump={jump} onTogglePast={togglePast}
        hasPast={!!data && (data.missing.length > 0 || data.semesters.some((s) => s.state === "completed"))}>
        {status && (
          <div role={status.kind === "error" ? "alert" : "status"} className={`flex min-h-9 flex-wrap items-center gap-2 rounded-2xl border px-3 py-1 text-sm font-bold ${status.kind === "ok" ? "border-[#a8d8b6] bg-[#eaf6ee] text-[#11663a]" : "border-[#f1afaf] bg-[#fdeded] text-[#a8231b]"}`}>
            <span>{status.text}</span>
            {status.undo && <button type="button" disabled={busy} className="underline" onClick={() => void send(status.undo!, true)}>Undo</button>}
            {status.kind === "ok" && !status.planUnchanged && <Link href="/timeline" className="underline">Review details in timeline</Link>}
            <button type="button" aria-label="Dismiss message" onClick={() => setStatus(null)}>✕</button>
          </div>
        )}
        {!full && (
          <form className="flex h-10 w-80 max-w-full items-center gap-2 rounded-full border border-line bg-surface py-1 pr-1 pl-3.5 shadow-[0_2px_8px_rgba(0,0,0,0.06)]" onSubmit={(e) => { e.preventDefault(); askBuddy({ text: ask, screen: "PLAN" }); setAsk(""); }}>
            <Sparkles aria-hidden className="size-4 flex-none text-purple" />
            <input value={ask} onChange={(e) => setAsk(e.target.value)} placeholder="Ask Polaris about your goals" aria-label="Ask Polaris about your goals" className="min-w-0 flex-1 bg-transparent text-sm outline-none" />
            <button type="submit" disabled={!ask.trim()} aria-label="Ask" className="grid size-8 flex-none place-items-center rounded-full bg-accent text-white disabled:opacity-50"><ArrowUp aria-hidden className="size-4" /></button>
          </form>
        )}
        {full && !editing && <button type="button" className={PILL} onClick={() => setFull(false)}>Back to timeline</button>}
        {editing && <button type="button" className={PILL} disabled={busy} onClick={() => askBuddy({ text: "I want to switch to a new goal.", screen: "PLAN" })}><ArrowRightLeft aria-hidden className="size-4" />Switch to a new goal</button>}
        {editing && <button type="button" onClick={stop} disabled={busy} className={PILL}>Cancel changes</button>}
        <button type="button" disabled={!current || busy} className={DARK}
          onClick={() => { if (!editing) { setStatus(null); setSelected(null); setFull(true); setEditing(true); requestAnimationFrame(jump); } else void confirm(); }}>
          {!editing && <Pencil aria-hidden className="size-4" />}{!editing ? "Edit goal plan" : busy ? "Checking…" : "Confirm changes"}
        </button>
      </PlanHeader>

      <details className="mt-4 rounded-2xl border border-hover bg-surface px-4 py-3">
        <summary className="cursor-pointer text-[15px] font-bold text-ink">Your current semester's courses</summary>
        <div className="pt-3"><CurrentCourses /></div>
        <p className="pt-3 text-[13px] text-muted">Missing courses from earlier semesters? Press “Show past” above and add them there.</p>
      </details>

      <div className="pt-4">
        {plan.failure instanceof ApiError && plan.failure.code === "NO_PLAN" ? (
          <div className="flex flex-col items-start gap-3 rounded-2xl border border-hover bg-surface p-5">
            <p className="text-sm text-muted">No courses are planned yet. Polaris plans them when you ask.</p>
            <button type="button" className={DARK} disabled={busy} onClick={() => void planCourses()}>{busy ? "Planning…" : "Plan my courses"}</button>
          </div>
        ) : (
        <Loaded state={plan} label="Loading your plan…">
          {(d) => (
            !full ? (
              <GoalsOverview data={d} showPast={showPast} pick={pick} onPick={setPick} selected={selected} onSelect={setSelected} details={(sel) => detail(d, sel)}
                onFull={() => setFull(true)} onMissingSaved={() => { plan.retry(); study.retry(); window.dispatchEvent(new Event("buddy:changed")); }} />
            ) : (
            <div className="flex flex-col gap-3.5">
              {editing && <p className="text-[13px] text-muted">Only this semester’s courses and skills can be changed here. Later semesters follow the planner.{current?.unregistered && " These come from your plan; save changes to register them."}</p>}
              {showPast && d.missing.length > 0 && <MissingSemesters numbers={d.missing} months={d.missingWhen} onSaved={() => { plan.retry(); study.retry(); window.dispatchEvent(new Event("buddy:changed")); }} />}
              {d.semesters.filter((s) => showPast || s.state !== "completed").map((s) => {
                const now = s.state === "now";
                return (
                  <SemesterCard key={s.number} semester={s} courses={now ? courses : s.courses} skills={now ? skills : []} spi={checks.spi(s.number)}
                    maxCredits={d.maxCredits} done={checks.done} selected={selected} onSelect={setSelected}
                    details={(sel) => detail(d, sel)}
                    addedSkills={now && editing && skillsChanged ? (
                      <ul className="grid gap-2">
                        {added.map((s) => (
                          <li key={s.skill_id} className={`${ROW} border border-dashed border-accent bg-surface`}>
                            <CircleDot aria-hidden className="size-4 flex-none text-sub" /><b className="mr-auto min-w-0 truncate text-sm">{s.name}</b>
                            <button type="button" className="text-xs font-bold underline" onClick={() => setAdded((l) => l.filter((x) => x !== s))}>Undo add</button>
                          </li>
                        ))}
                        {added.length > 0 && (
                          <li>
                            <label className="grid gap-1">
                              <span className="mb-2 text-[12px] font-bold tracking-widest text-muted uppercase">Finish by</span>
                              <input type="date" required min={today} value={finishBy} onChange={(e) => setFinishBy(e.target.value)} className="h-10 rounded-xl border border-line bg-surface px-3 text-sm" />
                            </label>
                          </li>
                        )}
                        {removed.map((r) => (
                          <li key={r.id} className="flex items-center gap-2 text-xs text-muted">
                            <span className="mr-auto line-through">{r.title}</span>
                            <button type="button" className="font-bold underline" onClick={() => setRemoved((l) => l.filter((x) => x !== r))}>Undo remove</button>
                          </li>
                        ))}
                      </ul>
                    ) : undefined}
                    skillAdder={now && editing ? (
                      <>
                        <button type="button" aria-expanded={adding} onClick={() => setAdding(!adding)} className="flex min-h-11 items-center justify-center gap-2 rounded-xl border border-dashed border-line-strong text-sm font-bold hover:border-text"><ToggleLabel open={adding} close="Back to my skills"><Plus aria-hidden className="size-4" />Add skill</ToggleLabel></button>
                        {adding && <SkillSuggestionList list={offered} error={suggested.error} onAdd={add} />}
                      </>
                    ) : undefined}
                    onRemove={now && editing ? (code) => edit(courses.filter((c) => c.code !== code)) : undefined}
                    adder={now && editing ? <CourseAdder term={s.term} taken={courses} onAdd={(c) => edit([...courses, c])} /> : undefined}
                    footer={now && editing && preview && (
                      <div role="status" className="flex flex-wrap items-center gap-3.5 border-t border-line px-4 py-3.5">
                        <div className="mr-auto min-w-0">
                          <b className="block text-sm">{[...(preview.registers ? [`Register ${courses.length} courses`] : []), ...preview.added.map((c) => `Add ${c}`), ...preview.dropped.map((c) => `Drop ${c}`)].join(", ")}</b>
                          {!preview.planUnchanged && <span className="text-xs text-muted">This will affect your timeline and schedule.</span>}
                          {preview.effects.length > 0 && <ul className="mt-1 list-disc pl-4 text-xs text-sub">{preview.effects.slice(0, 5).map((e) => <li key={e}>{e}</li>)}</ul>}
                        </div>
                        <button type="button" disabled={busy} className={PILL} onClick={() => setPreview(null)}>Change plan</button>
                        <button type="button" disabled={busy} className={DARK} onClick={() => void send(codes(courses), true, registered.length ? codes(registered) : undefined)}>{busy ? "Replanning…" : "Accept changes"}</button>
                      </div>
                    )} />
                );
              })}
            </div>
            )
          )}
        </Loaded>
        )}
        {study.error && !study.error.includes("no goal yet") && <p role="alert" className="pt-3 text-[13px] text-muted">Study items could not be loaded: {study.error}</p>}
      </div>
    </div>
  );
}
