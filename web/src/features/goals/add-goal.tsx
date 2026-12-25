"use client";

/* The Add-a-goal screens: set the goal, then rate the goal's topics (saved without a replan). Planning courses and
 * scheduling the week are separate steps the student starts themselves. A short-term goal goes to the chat. */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { SchedulePicker } from "@/features/journey/schedule-week";
import { Celebration } from "@/features/onboarding/goal/celebration";
import { OnboardingFrame, Question } from "@/features/onboarding/welcome/frame";
import { useApi } from "@/hooks/use-api";
import type { RatingSkill, RatingTopics } from "@/app/api/goals/wizard/route";
import { api, ApiError } from "@/lib/api";
import { SHORT_GOAL_KEY } from "@/lib/buddy";
import { ROUTES } from "@/lib/constants";
import "./add-goal.css";

type Step = "goal" | "skills" | "mastery" | "plan" | "slots" | "done";
type Skill = { name: string; topics: string[] };

const LEVELS = ["New to this", "Heard of it", "Learning it", "Comfortable", "Strong", "Expert"];
const toggle = <T,>(list: T[], item: T) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);

/** Catalogue goals, those sharing most words with what was typed first. */
function closest(options: { id: string; name: string }[], typed: string) {
  const words = typed.toLowerCase().split(/\W+/).filter((w) => w.length > 2);
  const score = (name: string) => words.filter((w) => name.toLowerCase().includes(w)).length;
  return [...options].sort((a, b) => score(b.name) - score(a.name)).slice(0, 6).map((o) => o.name);
}

/** `rate`: the screen is opened for a goal that is already set (goal exploring or chat): it starts at the topic ratings,
 *  runs the same plan and schedule steps and leaves to `rate` when done. */
export function AddGoal({ rate }: { rate?: string }) {
  const router = useRouter();
  const [loaded, setLoaded] = useState(!rate);
  const [leaving, setLeaving] = useState(false);
  const [step, setStep] = useState<Step>(rate ? "skills" : "goal");
  const [known, setKnown] = useState<string[]>([]);
  const [rating, setRating] = useState<Record<string, number>>({});
  const [ticked, setTicked] = useState<string[]>([]);
  const [skill, setSkill] = useState(0);
  const [skills, setSkills] = useState<RatingSkill[]>([]);
  /** The goal's optional skills, offered to add; `added` are the ones the student took (rated like the rest). */
  const [optional, setOptional] = useState<RatingSkill[]>([]);
  const [added, setAdded] = useState<string[]>([]);
  const [planned, setPlanned] = useState(false);
  const [goal, setGoal] = useState("");
  const [term, setTerm] = useState("Long-term goal");
  const [due, setDue] = useState("");
  const options = useApi<{ id: string; name: string }[]>("/api/goals/wizard");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!rate) return;
    api<RatingTopics>("/api/goals/rating")
      .then((found) => (found.goal && setGoal(found.goal), found.skills.length || found.optional?.length
        ? (setSkills(found.skills), setOptional(found.optional ?? []), setLoaded(true))
        : (setStep("plan"), setLoaded(true))))
      .catch((e) => { setError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t reach Polaris. Check your connection and try again."); setLoaded(true); });
  }, [rate, router]);

  const asSkill = (s: RatingSkill): Skill => ({ name: s.name, topics: s.topics.map((t) => t.title) });
  const all: Skill[] = skills.map(asSkill);
  const extra = optional.filter((s) => added.includes(s.name));
  /** Rated: the known skills picked (or every essential one), then each optional skill added. */
  const chosen = [...(known.length ? all.filter((s) => known.includes(s.name)) : all), ...extra.map(asSkill)];
  /** Asking "which do you know" needs essential skills; with only optional ones there is just the offer. */
  const nothingToRate = !chosen.length;

  async function saveRatings() {
    setBusy(true);
    setError("");
    try {
      const topics = [...skills, ...extra].flatMap((s) => s.topics.map((t) => ({ skill: s, id: t.topic_id, key: `${s.name}|${t.title}`, title: t.title })));
      // an untouched topic is a 0, unless a quiz was asked for it
      const ratings = topics.filter((t) => rating[t.key] !== undefined || !ticked.includes(t.key)).map((t) => ({ topic_id: t.id, rating: rating[t.key] ?? 0 }));
      await api("/api/goals/wizard", { method: "PUT", body: JSON.stringify({
        ratings, ...(optional.length ? { optional: extra.map((s) => s.skill_id) } : {}) }) });
      // one quiz per skill with ticked topics, four at most (each is a paid model call); the goal stands without them
      const quizzes = [...skills, ...extra]
        .map((s) => ({ skillId: s.skill_id, topic: topics.filter((t) => t.skill === s && ticked.includes(t.key)).map((t) => t.title).join(", ") }))
        .filter((q) => q.topic)
        .slice(0, 4);
      await Promise.allSettled(quizzes.map((q) => api("/api/quizzes", { method: "POST", body: JSON.stringify(q) })));
      setStep("plan");
    } catch (e) {
      setError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t reach Polaris. Check your connection and try again.");
    }
    setBusy(false);
  }

  /** The courses up to the furthest goal deadline (plan.requested); the week is the next button. */
  async function planCourses() {
    setBusy(true);
    setError("");
    try {
      await api("/api/roadmap/plan", { method: "POST" });
      setPlanned(true);
    } catch (e) {
      setError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t plan your courses. Check your connection and try again.");
    }
    setBusy(false);
  }

  async function chooseGoal() {
    const typed = goal.trim();
    if (!typed) return setError("Type your aim or pick a suggestion first.");
    if (term === "Short-term goal") {
      sessionStorage.setItem(SHORT_GOAL_KEY, typed);
      return router.push(ROUTES.dashboard);
    }
    if (!due) return setError("Pick the date you want to reach this goal by.");
    const match = options.data?.find((o) => o.name.toLowerCase() === typed.toLowerCase());
    if (!match) return setError("Polaris can’t plan towards that wording yet. Pick the closest suggestion below.");
    setBusy(true);
    setError("");
    try {
      const found = await api<RatingTopics>("/api/goals/wizard", { method: "POST", body: JSON.stringify({ goalId: match.id, targetDate: due }) });
      setSkills(found.skills);
      setOptional(found.optional ?? []);
      setKnown([]);
      setAdded([]);
      setSkill(0);
      // nothing left to ask about when grades and quizzes already cover the goal and it has no optional skills
      setStep(found.skills.length || found.optional?.length ? "skills" : "plan");
    } catch (e) {
      setError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t reach Polaris. Check your connection and try again.");
    }
    setBusy(false);
  }

  const goalTab = { num: "01", label: "Your goal", aria: "Back to your goal", href: ROUTES.addGoal, width: "96%", offset: 8, color: "#D3D5E1", onClick: () => setStep("goal") };
  const frame = {
    goal: { num: "01", name: "Your goal", offset: 8, back: [] },
    skills: { num: "01", name: "Your goal", offset: 8, back: [] },
    mastery: { num: "02", name: "Skill mastery", offset: 100, back: rate ? [] : [goalTab] },
    plan: { num: "03", name: "Plan courses", offset: 290, back: [] },
    slots: { num: "04", name: "Schedule", offset: 490, back: [] },
    done: { num: "05", name: "Your goal", offset: 8, back: [] },
  }[step];
  return (
    <OnboardingFrame key={step} {...frame} cardClassName={`ag-card ag-${step}`}>
      {/* after the goal is set every step can be left: the goal stays; ratings not yet saved are dropped */}
      {loaded && step !== "goal" && step !== "done" && (
        <div className="ag-homeRow"><Link className="obwf-skip ag-home" href={ROUTES.dashboard}>Back to home</Link></div>
      )}
      {step === "goal" && (
        <>
          <StepBar at={1} />
          <div className="ag-head">
            <Question>What do you want to achieve with this new goal?</Question>
            <p>Tell Polaris your aim in your own words, or pick a suggestion. Planning your courses comes next, when you are ready.</p>
          </div>
          <div className="ag-fields">
            <label className="ag-goalField">
              <span className="ag-legend">Your goal</span>
              <input type="text" autoComplete="off" maxLength={200} placeholder="e.g. Become a product designer at a startup" value={goal} onChange={(e) => setGoal(e.target.value)} />
            </label>
            <Chips legend="Suggested goals · pick one" name="suggestion" options={closest(options.data ?? [], goal)} picked={[goal]} onPick={(g) => { setGoal(g); setError(""); }} one />
            {term === "Long-term goal" && (
              <label className="ag-goalField">
                <span className="ag-legend">By when?</span>
                <input type="date" value={due} min={new Date().toISOString().slice(0, 10)} onChange={(e) => setDue(e.target.value)} />
              </label>
            )}
            <Chips legend="Is this a long-term or a short-term goal?" hint="Short-term goals are smaller targets that help you along the way." name="term" options={["Long-term goal", "Short-term goal"]} picked={[term]} onPick={setTerm} one />
          </div>
          {(error || options.error) && <p className="ag-hint" role="alert">{error || options.error}</p>}
          <div className="ag-actions">
            <button type="button" className="obwf-skip" onClick={() => router.push(ROUTES.roadmap)}>Back to Goals</button>
            <Next onClick={chooseGoal} disabled={busy || (term === "Long-term goal" && !options.data)}>{busy ? "Setting your goal…" : "Set my goal"}</Next>
          </div>
        </>
      )}

      {!loaded && <Question>Loading your topics…</Question>}

      {loaded && step === "skills" && (
        <>
          <StepBar at={2} />
          <div className="ag-head">
            <Question>{all.length ? "Which of these skills do you already know?" : "Want to add any optional skills?"}</Question>
            <p>{all.length
              ? `Pick the skills that already work towards ${goal.trim() ? `your goal, ${goal.trim()}` : "your goal"}. Next you will tell Polaris how well you know each one.`
              : "Your grades and quizzes already cover what your goal needs. You can still add optional skills."}</p>
          </div>
          <div className="ag-grow">
            {all.length > 0 && (
              <>
                <Chips legend="Skills you know · pick any" name="known" options={all.map((s) => s.name)} picked={known} onPick={(s) => { setKnown(toggle(known, s)); setSkill(0); }} big />
                <p className="ag-count" role="status">
                  {known.length ? `${known.length} ${known.length === 1 ? "skill" : "skills"} picked` : "None picked yet. You can skip this if you are starting from scratch."}
                </p>
              </>
            )}
            {optional.length > 0 && (
              <>
                <Chips
                  legend="Want to add any of these? · optional"
                  hint="They help with your goal but are not required. Add the ones you want Polaris to plan for; you will rate them too. The rest stay out of your plan."
                  name="optional" options={optional.map((s) => s.name)} picked={added}
                  onPick={(s) => { setAdded(toggle(added, s)); setSkill(0); }} big
                />
                <p className="ag-count" role="status">
                  {added.length ? `${added.length} optional ${added.length === 1 ? "skill" : "skills"} added` : "None added."}
                </p>
              </>
            )}
          </div>
          {error && <p className="ag-hint" role="alert">{error}</p>}
          <div className="ag-actions">
            <button type="button" className="obwf-skip" onClick={() => setStep(rate ? "plan" : "goal")}>{rate ? "Skip" : "Back"}</button>
            {nothingToRate
              ? <Next onClick={saveRatings} disabled={busy}>{busy ? "Saving…" : "Continue"}</Next>
              : <Next onClick={() => setStep("mastery")}>Continue</Next>}
          </div>
        </>
      )}

      {step === "mastery" && (
        <Mastery
          skills={chosen} at={skill} setAt={setSkill}
          rating={rating} rate={(key, value) => setRating((r) => ({ ...r, [key]: value }))}
          ticked={ticked} tick={(key) => setTicked(toggle(ticked, key))}
          onBack={() => setStep("skills")}
          onDone={saveRatings} busy={busy} error={error}
        />
      )}

      {step === "plan" && (
        <>
          <div className="ag-head"><Question>Plan your courses</Question></div>
          <div className="ag-grow">
            <p className="ag-hint">Polaris plans your courses up to the furthest deadline of your goals.</p>
            {planned && <p role="status">Your plan is ready — check it out under Goals.</p>}
            {error && <p className="ag-hint" role="alert">{error}</p>}
          </div>
          <div className="ag-actions">
            {planned ? <Next onClick={() => setStep("slots")}>Continue</Next>
              : <Next onClick={planCourses} disabled={busy}>{busy ? "Planning…" : "Plan my courses"}</Next>}
          </div>
        </>
      )}

      {step === "slots" && <SchedulePicker label="Schedule now" note="Check it out under Schedule." onBack={() => setStep("plan")} onBuilt={() => setStep("done")} />}

      {step === "done" && (
        <Celebration goal={goal.trim() || "Your new goal"} leaving={leaving} to={rate ?? ROUTES.dashboard}>
          <button type="button" className="obwf-cta obwf-primary" onClick={() => setLeaving(true)} disabled={leaving}>
            Done <span aria-hidden="true">→</span>
          </button>
        </Celebration>
      )}
    </OnboardingFrame>
  );
}

function Next({ onClick, disabled, children }: { onClick: () => void; disabled?: boolean; children: string }) {
  return (
    <button type="button" className="obwf-cta obwf-primary" onClick={onClick} disabled={disabled}>
      {children} <span aria-hidden="true">→</span>
    </button>
  );
}

function StepBar({ at }: { at: 1 | 2 }) {
  return (
    <div className="ag-progress">
      <b className="ag-legend">Step {at} of 2</b>
      <div className="ag-bars" aria-hidden="true">
        <span data-on="true" />
        <span data-on={at === 2} />
      </div>
    </div>
  );
}

function Chips({ legend, hint, name, options, picked, onPick, one, big }: {
  legend: string; hint?: string; name: string; options: string[]; picked: string[];
  onPick: (option: string) => void; one?: boolean; big?: boolean;
}) {
  return (
    <fieldset className={`ag-chips ${big ? "ag-big" : ""}`}>
      <legend className="ag-legend">{legend}</legend>
      {hint && <p className="ag-hint">{hint}</p>}
      <div>
        {options.map((option) => (
          <label key={option}>
            <input type={one ? "radio" : "checkbox"} name={name} checked={picked.includes(option)} onChange={() => onPick(option)} />
            <span>{option}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Mastery({ skills, at, setAt, rating, rate, ticked, tick, onBack, onDone, busy, error }: {
  skills: Skill[]; at: number; setAt: (i: number) => void;
  rating: Record<string, number>; rate: (key: string, value: number) => void;
  ticked: string[]; tick: (key: string) => void; onBack: () => void; onDone: () => void; busy: boolean; error: string;
}) {
  const index = Math.min(at, skills.length - 1);
  const current = skills[index];
  // Every topic starts at 0 (new to this): nobody has to click 0, and only a real answer moves it.
  const answered = (name: string, topic: string) => rating[`${name}|${topic}`] !== undefined || ticked.includes(`${name}|${topic}`);
  const count = current.topics.filter((t) => answered(current.name, t)).length;
  const last = index === skills.length - 1;

  return (
    <>
      <div className="ag-head"><Question>How well do you know each topic?</Question></div>
      <div className="ag-progress">
        <b className="ag-legend" role="status">Skill {index + 1} of {skills.length}</b>
        <div className="ag-dots">
          {skills.map((s, i) => (
            <button key={s.name} type="button" aria-label={`${s.name}${s.topics.every((t) => answered(s.name, t)) ? ", rated" : ""}`} aria-current={i === index ? "step" : undefined} data-done={s.topics.every((t) => answered(s.name, t))} onClick={() => setAt(i)} />
          ))}
        </div>
      </div>
      <div className="ag-carousel">
        <button type="button" className="ag-arrow" aria-label="Previous skill" disabled={index === 0} onClick={() => setAt(index - 1)}>
          <span aria-hidden="true">&lt;</span>
        </button>
        <div className="ag-deck" data-before={Math.min(index, 2)} data-after={Math.min(skills.length - 1 - index, 2)}>
          <i aria-hidden="true" /><i aria-hidden="true" /><i aria-hidden="true" /><i aria-hidden="true" />
          <section aria-label={current.name} className="ag-skill">
            <div className="ag-skillHead">
              <h2>{current.name}</h2>
              <span className="ag-hint">{current.topics.length} topics</span>
              <span className="ag-badge" data-done={count === current.topics.length}>{count === current.topics.length ? "All adjusted" : `${count} of ${current.topics.length} adjusted`}</span>
            </div>
            <div className="ag-row ag-rowHead" aria-hidden="true">
              <span>Topic</span>
              <span className="ag-ends"><span>New</span><span>Expert</span></span>
              <span>Don’t know? Take quiz</span>
            </div>
            {current.topics.map((topic) => {
              const key = `${current.name}|${topic}`;
              const value = rating[key];
              const checked = ticked.includes(key);
              const level = checked && value === undefined ? "Quiz me" : `${value ?? 0} · ${LEVELS[value ?? 0]}`;
              return (
                <div key={key} className="ag-row">
                  <div className="ag-topic">
                    <b>{topic}</b>
                    <span data-rated={value !== undefined}>{level}</span>
                  </div>
                  <input
                    type="range" min={0} max={5} step={1} value={value ?? 0} data-rated={value !== undefined}
                    aria-label={`${topic} mastery, 0 new to 5 expert`} aria-valuetext={level}
                    onChange={(e) => rate(key, Number(e.target.value))}
                    // 0 does not count as a change, so a click or key press on it must still rate the topic
                    onPointerUp={(e) => rate(key, Number(e.currentTarget.value))}
                    onKeyUp={(e) => { if (/^(Arrow|Home|End)/.test(e.key)) rate(key, Number(e.currentTarget.value)); }}
                  />
                  <label className="ag-tick">
                    <input type="checkbox" aria-label={`Quiz me on ${topic}`} checked={checked} onChange={() => tick(key)} />
                    <span aria-hidden="true">✓</span>
                  </label>
                </div>
              );
            })}
          </section>
        </div>
        <button type="button" className="ag-arrow" aria-label="Next skill" disabled={last} onClick={() => setAt(index + 1)}>
          <span aria-hidden="true">&gt;</span>
        </button>
      </div>
      {error && <p className="ag-hint" role="alert">{error}</p>}
      <div className="ag-actions">
        <p className="ag-note">Every topic starts at 0 (new to this); slide it up to 5 (expert) where you know more. Tick the box if you are not sure: a quiz on it is added to your Quizzes tab.</p>
        <button type="button" className="obwf-skip" onClick={() => (index ? setAt(index - 1) : onBack())}>Back</button>
        {last ? <Next onClick={onDone} disabled={busy}>{busy ? "Saving…" : "Continue"}</Next> : <Next onClick={() => setAt(index + 1)}>Next</Next>}
      </div>
    </>
  );
}
