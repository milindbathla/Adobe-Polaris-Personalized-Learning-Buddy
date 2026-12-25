"use client";

import { ArrowRight, ArrowUp, Check, ChevronLeft, ChevronRight, Flag, Info, LocateFixed } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import { useTopicChecks } from "@/features/course/topic-checks";
import { Loaded } from "@/features/roadmap/loaded";
import { meetingText, semesterPercent } from "@/features/roadmap/semesters/shared";
import type { PlanCard, PlanSemester, SemesterPlan } from "@/features/roadmap/types";
import { useApi } from "@/hooks/use-api";
import { askBuddy } from "@/lib/buddy";
import { ROUTES } from "@/lib/constants";
import "./roadmap.css";

/* The spine's geometry, in pixels: first semester, distance between semesters, flag after the last one. */
const X0 = 420;
const GAP = 480;
const TAIL = 300;
const CARD_TOP = 148;

/** A semester on the spine. `data` is missing for an earlier semester with nothing on record. */
type Stop = { n: number; data?: PlanSemester };

const STATE = {
  completed: { pill: "done", label: "Completed" },
  now: { pill: "current", label: "You are here" },
  suggested: { pill: "next", label: "Suggested" },
  missing: { pill: "missing", label: "Nothing on record" },
} as const;
const stateOf = (s: Stop) => STATE[s.data?.state ?? "missing"];
const countText = (n: number) => `${n} ${n === 1 ? "course" : "courses"}`;

/** The board's "Roadmap overview · Stepped", drawn from the plan that accepting the goal has just built. */
export function RoadmapOverview() {
  const plan = useApi<SemesterPlan>("/api/roadmap/semesters");
  const [ask, setAsk] = useState("");

  return (
    <div className="obr-page">
      <div className="obr-head">
        <h1>Goals</h1>
        <form className="obr-ask" onSubmit={(e) => { e.preventDefault(); askBuddy({ text: ask.trim() || undefined }); setAsk(""); }}>
          <BuddyMark aria-hidden className="size-5 flex-none" />
          <input aria-label="Ask Polaris about your goals" placeholder="Ask Polaris about your goals" autoComplete="off" value={ask} onChange={(e) => setAsk(e.target.value)} />
          <button type="submit" aria-label="Ask"><ArrowUp aria-hidden className="size-4" /></button>
        </form>
      </div>
      <Loaded state={plan} label="Loading your roadmap…">
        {(data) => <Stepped data={data} />}
      </Loaded>
      {/* The way on stays available when the plan cannot be read. */}
      {!plan.data && <Link className="obr-full obr-alone" href={ROUTES.dashboard}>Go to your dashboard<ArrowRight aria-hidden className="size-4" /></Link>}
    </div>
  );
}

function Stepped({ data }: { data: SemesterPlan }) {
  const checks = useTopicChecks();
  const stops: Stop[] = [...data.missing.map((n) => ({ n })), ...data.semesters.map((s) => ({ n: s.number, data: s }))].sort((a, b) => a.n - b.n);
  const current = Math.max(0, stops.findIndex((s) => s.data?.state === "now"));
  const [selected, setSelected] = useState(current);
  const [view, setView] = useState({ left: 0, width: 1, total: 1 });
  const [cardHeight, setCardHeight] = useState(380);
  const scroller = useRef<HTMLDivElement>(null);

  const xOf = (i: number) => X0 + GAP * i;
  const goalX = xOf(stops.length - 1) + TAIL;
  const width = goalX + 110;
  const lastReached = xOf(current);
  const percent = (s: Stop) => (s.data ? semesterPercent(s.data, checks.done) : 0);

  const sync = useCallback(() => {
    const el = scroller.current;
    if (el) setView({ left: el.scrollLeft, width: el.clientWidth, total: el.scrollWidth });
  }, []);

  const centre = useCallback((i: number, behavior: ScrollBehavior) => {
    const el = scroller.current;
    const stop = el?.querySelector<HTMLElement>(`[data-stop="${i}"]`);
    if (!el || !stop) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollTo({ left: stop.offsetLeft - el.clientWidth / 2, behavior: still ? "auto" : behavior });
  }, []);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    // Re-centre when the width changes only: the height changes with each card, and must not cut a smooth scroll short.
    let last = 0;
    const sized = new ResizeObserver(() => {
      if (el.clientWidth !== last) centre(Number(el.dataset.selected), "auto");
      last = el.clientWidth;
      sync();
    });
    sized.observe(el);
    return () => sized.disconnect();
  }, [centre, sync]);

  const pick = (i: number) => {
    const next = Math.max(0, Math.min(stops.length - 1, i));
    setSelected(next);
    centre(next, "smooth");
  };

  const atLeft = view.left < 4;
  const atRight = view.left > view.total - view.width - 4;
  const mask = `linear-gradient(90deg, ${atLeft ? "#000 0" : "transparent 0, #000 72px"}, ${atRight ? "#000 100%" : "#000 calc(100% - 72px), transparent 100%"})`;
  const stop = stops[selected];
  const start = stops[0].n === 1 ? stops[0].data?.when.replace(/ to [A-Za-z]+/, "") : undefined;

  return (
    <>
      <div className="obr-tools">
        <span className="obr-label">Goal</span>
        <span className="obr-chip">{data.goal}</span>
        <button type="button" className="obr-chip" onClick={() => pick(current)}><LocateFixed aria-hidden className="size-4" />Jump to current</button>
      </div>

      <section className="obr-panel" aria-label="Goal roadmap">
        <div className="obr-legend" aria-hidden="true">
          <span><i className="done" />Completed</span><span><i className="selected" />Selected</span>
          <span><i className="next" />Upcoming</span><span><i className="ai" />AI suggested</span>
        </div>
        <div ref={scroller} data-selected={selected} className="obr-vp" onScroll={sync} tabIndex={0} role="region"
          aria-label="Goals. Scroll sideways along the semesters" style={{ maskImage: mask, WebkitMaskImage: mask }}>
          <div className="obr-stage" style={{ width, height: CARD_TOP + cardHeight + 24 }}>
            <svg className="obr-path" width={width} height={CARD_TOP} aria-hidden="true">
              <defs>
                <linearGradient id="obr-spine" gradientUnits="userSpaceOnUse" x1="24" y1="0" x2={lastReached} y2="0">
                  <stop offset="0" stopColor="#9FD4F8" /><stop offset="1" stopColor="#C59ADB" />
                </linearGradient>
              </defs>
              <line x1="24" y1="92" x2={goalX} y2="92" stroke="#EBEBEB" strokeWidth="6" strokeLinecap="round" />
              <line x1="24" y1="92" x2={lastReached} y2="92" stroke="url(#obr-spine)" strokeWidth="6" strokeLinecap="round" />
              <circle cx="24" cy="92" r="8" fill="#9FD4F8" />
            </svg>
            {start && <div className="obr-mark obr-start"><small>Start</small>{start}</div>}
            <ol aria-label="Semesters">
              {stops.map((s, i) => (
                <li key={s.data?.term ?? s.n} data-stop={i} className="obr-sem" style={{ left: xOf(i) }}>
                  <button type="button" className={`obr-pill ${stateOf(s).pill}`} aria-pressed={selected === i} onClick={() => pick(i)}>
                    {s.data?.state === "completed" && <Check aria-hidden className="size-3.5" strokeWidth={3.4} />}
                    {i === current && s.data?.state === "now" && (
                      <span className="obr-ring" aria-hidden="true" style={{ "--obr-done": `${percent(s)}%` } as React.CSSProperties}><span>{percent(s)}%</span></span>
                    )}
                    Sem {s.n}
                    <span className="sr-only">, {stateOf(s).label}{s.data?.state === "now" ? `, ${percent(s)}% complete` : ""}</span>
                  </button>
                </li>
              ))}
            </ol>
            <div className="obr-flag" style={{ left: goalX }} aria-hidden="true"><Flag className="size-5" /></div>
            <div className="obr-mark obr-goal" style={{ left: goalX }}><small>Long-term goal</small>{data.goal}</div>

            <Card key={stop.data?.term ?? stop.n} stop={stop} left={xOf(selected)} percent={percent(stop)} onHeight={setCardHeight} />
            {[selected - 1, selected + 1].filter((i) => stops[i]).map((i) => {
              const s = stops[i];
              return (
                <button key={s.data?.term ?? s.n} type="button" className={`obr-note obr-side ${s.data?.state === "suggested" ? "ai" : ""}`} style={{ left: xOf(i) }} onClick={() => pick(i)}>
                  <span className="obr-tab">Semester {s.n}</span>
                  <span className={`obr-status ${stateOf(s).pill}`}>{stateOf(s).label}</span>
                  {s.data && <span className="obr-when">{s.data.when}</span>}
                  {s.data && <span className="obr-count">{countText(s.data.courses.length)}</span>}
                </button>
              );
            })}
          </div>
        </div>
      </section>

      <div className="obr-foot">
        <div>{selected !== current && <button type="button" className="obr-chip" onClick={() => pick(current)}>Back to Sem {stops[current].n}</button>}</div>
        <div className="obr-mid">
          <button type="button" className="obr-arrow" aria-label="Previous semester" disabled={selected === 0} onClick={() => pick(selected - 1)}><ChevronLeft aria-hidden className="size-[18px]" /></button>
          <div className="obr-rail" role="group" aria-label="Jump to a semester">
            <span className="obr-window" aria-hidden="true" style={{ left: `${(view.left / view.total) * 100}%`, width: `${(view.width / view.total) * 100}%` }} />
            {stops.map((s, i) => (
              <button key={s.data?.term ?? s.n} type="button" className={`obr-dot ${stateOf(s).pill}`} aria-label={`Go to semester ${s.n}${i === current ? ", current" : ""}`}
                title={`Sem ${s.n}`} style={{ left: `${(xOf(i) / width) * 100}%` }} onClick={() => pick(i)} />
            ))}
          </div>
          <button type="button" className="obr-arrow" aria-label="Next semester" disabled={selected === stops.length - 1} onClick={() => pick(selected + 1)}><ChevronRight aria-hidden className="size-[18px]" /></button>
        </div>
        <Link className="obr-full" href={ROUTES.roadmap}>Full Goals<ArrowRight aria-hidden className="size-4" /></Link>
      </div>
    </>
  );
}

/** The selected semester's folder card. Reports its height, so the stage grows with an opened course. */
function Card({ stop, left, percent, onHeight }: { stop: Stop; left: number; percent: number; onHeight: (h: number) => void }) {
  const [open, setOpen] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  const s = stop.data;

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const sized = new ResizeObserver(() => onHeight(el.offsetHeight));
    sized.observe(el);
    return () => sized.disconnect();
  }, [onHeight]);

  const courses = s?.courses ?? [];
  // Compulsory and elective are only told apart when the planner gave every course a slot.
  const slotted = courses.length > 0 && courses.every((c) => c.slot);
  const groups = (slotted
    ? [["Compulsory courses", courses.filter((c) => !c.elective)], ["Electives", courses.filter((c) => c.elective)]] as const
    : [["Courses", courses]] as const).filter(([, list]) => list.length);
  const skills = [...new Set(courses.flatMap((c) => (c.builds ? [c.builds] : [])))];

  return (
    <div ref={ref} className={`obr-note obr-cur ${s?.state === "suggested" ? "ai" : ""}`} role="region" aria-label={`Semester ${stop.n}, ${stateOf(stop).label}`} style={{ left, top: CARD_TOP }}>
      <span className="obr-tab" aria-hidden="true">Semester {stop.n}</span>
      <div className="obr-cardhead">
        <h2>{s?.when ?? `Semester ${stop.n}`}</h2>
        <span className={`obr-status ${stateOf(stop).pill}`}>{stateOf(stop).label}</span>
        {s?.week && <span className="obr-when">{s.week}</span>}
        {s && s.state !== "suggested" && <p className="obr-big"><strong>{percent}</strong>% complete</p>}
      </div>
      {s && s.state !== "suggested" && <div className="obr-bar" aria-hidden="true"><span style={{ width: `${percent}%` }} /></div>}
      {!s && <p className="obr-empty">There are no courses on record for this semester.</p>}
      {s && (
        <div className={skills.length ? "obr-body obr-split" : "obr-body"}>
          <div>
            {s.unregistered && <p className="obr-empty">Not registered yet: these courses come from your plan.</p>}
            {groups.map(([heading, list]) => (
              <div key={heading} className="obr-group">
                <h3>{heading} · {list.length}</h3>
                <ul>
                  {list.map((c) => <Course key={c.id} course={c} term={s.term} open={open === c.id} toggle={() => setOpen(open === c.id ? "" : c.id)} />)}
                </ul>
              </div>
            ))}
            {s.open.length > 0 && (
              <div className="obr-group">
                <h3>Open courses · {s.open.length}</h3>
                <ul>{s.open.map((o) => <li key={o.id} className="obr-course obr-openc"><b>{o.title}</b><span>{o.credits} credits</span></li>)}</ul>
              </div>
            )}
            {!courses.length && !s.open.length && <p className="obr-empty">No courses are listed for this semester.</p>}
          </div>
          {skills.length > 0 && (
            <div className="obr-group obr-goalskills">
              <h3>Goal skills</h3>
              <div className="obr-skills">{skills.map((k) => <span key={k}>{k}</span>)}</div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Course({ course: c, term, open, toggle }: { course: PlanCard; term: string; open: boolean; toggle: () => void }) {
  return (
    <li className={open ? "obr-course open" : "obr-course"}>
      <div className="obr-courserow">
        <span>{c.title}</span>
        <button type="button" aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} details for ${c.title}`} onClick={toggle}><Info aria-hidden className="size-4" /></button>
      </div>
      {open && <Details course={c} term={term} />}
    </li>
  );
}

function Details({ course: c, term }: { course: PlanCard; term: string }) {
  // Topics come with this semester's courses; for the others they are read when the course is opened.
  const fetched = useApi<{ topics: string[] }>(c.topics ? null : `/api/roadmap/course?code=${c.code}&term=${term}`);
  const topics = c.topics ?? fetched.data?.topics ?? [];
  return (
    <div className="obr-details">
      {c.why && <p><b>Why it’s in your plan:</b> {c.why}</p>}
      <dl>
        <div><dt>Course code</dt><dd>{c.code}</dd></div>
        <div><dt>Credits</dt><dd>{c.credits}</dd></div>
        <div><dt>Schedule</dt><dd>{meetingText(c.meetings)}</dd></div>
        {c.grade && <div><dt>Grade</dt><dd>{c.grade}</dd></div>}
      </dl>
      {fetched.loading && <p role="status">Loading topics…</p>}
      {fetched.error && <p role="alert">Topics could not be loaded.</p>}
      {topics.length > 0 && (
        <>
          <h4>Topics covered</h4>
          <div className="obr-skills">{topics.map((t) => <span key={t}>{t}</span>)}</div>
        </>
      )}
    </div>
  );
}
