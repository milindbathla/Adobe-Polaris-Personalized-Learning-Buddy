"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ROUTES } from "@/lib/constants";
import { shellClass } from "../about/folder-shell";
import { useStored } from "../about/store";
import { useOnboarding } from "../about/use-onboarding";
import "./goal-map.css";

const cx = (names: string) => names.split(" ").map((name) => `obm-${name}`).join(" ");

const PAGE_BACKGROUND = "radial-gradient(60% 55% at 50% 50%,rgba(124,77,255,.07) 0,rgba(124,77,255,0) 70%),linear-gradient(160deg,#F5F4F9 0%,#F1F1F6 55%,#F6F2F5 100%)";

/* Rings around "You", centred in a 900 × 700 field: the backend lists its best match first. */
const RING = { 1: [150, 120], 2: [270, 215], 3: [390, 300] } as const;
const TIER_NAME = { 1: "Strongest match", 2: "Good fit", 3: "Worth exploring" } as const;
type Tier = keyof typeof RING;
const tierAt = (index: number): Tier => (index < 2 ? 1 : index < 5 ? 2 : 3);
const ANGLES = [-30, 150, 40, 215, -110, 62, 5, 185, -65, 120];
/** A goal's centre in the field. */
const spotAt = (index: number): [number, number] => {
  const [rx, ry] = RING[tierAt(index)];
  const angle = (ANGLES[index] * Math.PI) / 180;
  return [450 + rx * Math.cos(angle), 350 + ry * Math.sin(angle)];
};

/**
 * Where the details card goes on the 1109 × 900 stage: beside the goal it describes, on the side that hides the
 * fewest other goals.
 */
const PANEL = { width: 340, height: 500, gap: 46, pad: 34 };
function panelSpot(index: number, count: number) {
  const field = { x: 1109 / 2 - 450, y: 78 };
  const at = (i: number) => { const [x, y] = spotAt(i); return [field.x + x, field.y + y]; };
  const { width: w, height: h, gap, pad } = PANEL;
  const [x, y] = at(index);
  const inside = ([px, py]: number[], [left, top]: number[], by: number) => px > left - by && px < left + w + by && py > top - by && py < top + h + by;
  const cost = (spot: number[]) => {
    let n = inside([x, y], spot, 10) ? 50 : 0;
    for (let i = 0; i < count; i++) if (i !== index && inside(at(i), spot, pad)) n += 1;
    return inside([field.x + 450, field.y + 350], spot, 0) ? n + 6 : n;
  };
  const [left, top] = [[x + gap, y - h / 2], [x - gap - w, y - h / 2], [x - w / 2, y + gap], [x - w / 2, y - gap - h]]
    .map(([l, t]) => [Math.max(0, Math.min(1109 - w, l)), Math.max(-10, Math.min(900 - h - 30, t))])
    .reduce((best, spot) => (cost(spot) < cost(best) ? spot : best));
  return { left: Math.round(left), top: Math.round(top) };
}

/**
 * Entry order, in seconds: You, then ring 1 and its goals, ring 2 and its goals, ring 3 and its goals.
 * `index` -1 is the ring itself; a goal waits for its ring and then for the goals before it.
 */
const RING_START = { 1: 0.7, 2: 2.0, 3: 3.3 } as const;
const revealAt = (tier: Tier, index: number) =>
  index < 0 ? RING_START[tier] : RING_START[tier] + 0.35 + 0.28 * (index - (tier === 1 ? 0 : tier === 2 ? 2 : 5));

const SHELLS: [Tier, React.CSSProperties][] = [
  [3, { left: 10, top: 0, width: 880, height: 700 }],
  [2, { left: 130, top: 85, width: 640, height: 530 }],
  [1, { left: 255, top: 185, width: 390, height: 330 }],
];

/* An option's detail also carries internal ids and scores; these are the parts written for the student. */
const SECTIONS = [["advantages", "For you"], ["disadvantages", "Against"]] as const;
const lines = (v: unknown) => (Array.isArray(v) ? v.map((x) => (x as { text?: unknown })?.text).filter((t): t is string => typeof t === "string") : []);

/** The backend's goal suggestions, nearest first. Picking one answers its "which goal?" question. */
export function GoalMapScreen() {
  const { view, busy, error, answer, edit, load } = useOnboarding();
  const q = view?.question ?? null;
  const choosing = q?.id === "goal_choice";
  const [picked, setPicked] = useState("");
  const asked = useRef(false);
  const sent = useRef(false);

  // Arriving from the goal screen: ask "which goal?" again. Decided once, on the first view: a later question that
  // is not "which goal?" is the reply to an answer given here, and asking again would undo it.
  useEffect(() => {
    if (!view || asked.current) return;
    if (choosing) {
      asked.current = true;
      return;
    }
    // P05: opened by URL before the chat has reached the goal suggestions: finish the chat first.
    const steps = (view.progress as { steps?: string[] }).steps ?? [];
    if (steps.indexOf(view.step) < steps.indexOf("suggestions")) return window.location.assign(`${ROUTES.onboard.about}?chat=1`);
    asked.current = true;
    void edit("goal_choice");
  }, [view, choosing, edit]);

  // After picking, any follow-up questions go to the chat.
  useEffect(() => {
    if (sent.current && q && !choosing) window.location.assign(q.id === "review" ? ROUTES.onboard.goal : `${ROUTES.onboard.about}?chat=1`);
  }, [q, choosing]);

  // "Keep exploring" is not a goal, so it is a link under the map rather than a node around You.
  const EXPLORE = "explore";
  const options = choosing ? q.options.filter((o) => o.value !== EXPLORE).slice(0, ANGLES.length) : [];
  const canExplore = choosing && q.options.some((o) => o.value === EXPLORE);
  const interestList = useStored<string[]>("pref:interests:list");
  const interestText = useStored<string>("pref:interests");
  const interests = interestList?.length ? interestList : interestText ? [interestText] : [];
  const back = `${ROUTES.onboard.about}?chat=1`;
  const router = useRouter();

  /** "Edit": ask the interests question again in the chat; the suggestions are recomputed from the new answer. */
  async function editInterests() {
    if (await edit("interests")) router.push(back);
  }
  const selected = options.find((o) => o.value === picked) ?? null;

  async function explore() {
    sent.current = true;
    if (!(await answer({ question_id: "goal_choice", selected: [EXPLORE] }))) sent.current = false;
  }

  async function choose() {
    if (!selected) return;
    sent.current = true;
    if (!(await answer({ question_id: "goal_choice", selected: [selected.value] }))) sent.current = false;
  }

  return (
    <main className={`${shellClass("root")} ${cx("gm-grain")}`} style={{ width: "100%", minHeight: "100dvh", overflow: "hidden", boxSizing: "border-box", padding: "28px 26px", background: PAGE_BACKGROUND, display: "flex", alignItems: "center", justifyContent: "center" }}>
      <div className={`${shellClass("rise")} ${cx("stage")}`}>
        <h1 id="q" className={shellClass("sr")}>Where could you go from here?</h1>
        <div className={cx("gm-stipbg")} aria-hidden="true" />
        <header className={cx("gm-head gm-reveal")} style={{ animationDelay: "0.1s" }}>
          <p className={cx("gm-eyebrow")} style={{ fontSize: 15.5, letterSpacing: "2.2px", fontWeight: 600 }}>Explore your path</p>
          <p style={{ margin: 0, fontSize: 15, color: "#56586D" }} role="status">
            {error || (busy ? "Loading…" : choosing ? "Closer to You means a stronger fit. Select a goal to see why it fits you." : "There are no suggestions to choose from.")}
          </p>
        </header>
        <div role="group" className={cx("gm-field")} aria-label="Goals that fit you: closer to You means a stronger match" style={{ position: "absolute", left: "50%", top: 78, marginLeft: -450, width: 900, height: 700 }}>
          <div className={cx("gm-aura")} aria-hidden="true" />
          {SHELLS.map(([tier, box]) => (
            <div key={tier} className={cx(`gm-shell s${tier}`)} aria-hidden="true" style={box}>
              <div className={cx("gm-reveal")} style={{ background: "radial-gradient(closest-side,rgba(124,77,255,0) 55%,rgba(124,77,255,.12) 85%,rgba(255,255,255,0) 100%)", animationDelay: `${revealAt(tier, -1)}s` }} />
            </div>
          ))}
          <div className={cx("gm-stip")} aria-hidden="true" />
          <div className={cx("gm-you")} aria-hidden="true"><strong className={cx("gm-reveal")} style={{ fontSize: 26, letterSpacing: "-0.5px" }}>You</strong></div>
          {options.map((o, i) => {
            const tier = tierAt(i);
            const [x, y] = spotAt(i);
            const on = o.value === picked;
            return (
              <button key={o.value} type="button" className={cx(`gm-node gt${tier}`)} aria-pressed={on} aria-label={`${o.label}, ${TIER_NAME[tier].toLowerCase()}`}
                onClick={() => setPicked(o.value)} data-no-motion
                style={{ left: Number(x.toFixed(1)), top: Number(y.toFixed(1)), zIndex: on ? 3 : 2 }}>
                <span className={cx("gm-reveal")} style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 6, animationDelay: `${revealAt(tier, i)}s` }}>
                  <span className={cx("gm-c")} style={on ? { background: "#4A43E0", color: "#FFFFFF" } : { background: tier === 1 ? "#CFC7F4" : "#E3E2EC", color: "#3B2E8C" }}>
                    {o.label.split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase()}
                  </span>
                  <span className={cx("gm-l")} style={{ whiteSpace: "normal" }}>{o.label}</span>
                </span>
              </button>
            );
          })}
        </div>

        <div className={cx("gm-foot gm-reveal")} style={{ animationDelay: `${revealAt(3, options.length) + 0.4}s` }}>
          {choosing && interests.length > 0 && (
            <div className={cx("gm-prefs")}>
              <span>Based on your interests</span>
              {interests.map((label) => (
                <button key={label} type="button" className={cx("gm-pref")} onClick={() => void editInterests()} disabled={busy}
                  title="Change your interests in the chat" data-no-motion>
                  {label}
                </button>
              ))}
            </div>
          )}
          <div className={cx("gm-acts")}>
            {canExplore && (
              <button type="button" className={cx("gm-act")} onClick={() => void explore()} disabled={busy} data-no-motion>
                None of these yet: keep exploring
              </button>
            )}
            {error && (
              <button type="button" className={cx("gm-act")} disabled={busy} data-no-motion
                onClick={() => { asked.current = false; void load(); }}>
                Try again
              </button>
            )}
            <Link href={back} className={cx("gm-act")} data-no-motion>Back to the chat</Link>
          </div>
        </div>

        {selected && (
          <aside aria-label="Goal details" aria-live="polite" className={cx("gm-panel")}
            style={{ position: "absolute", ...panelSpot(options.indexOf(selected), options.length), maxHeight: PANEL.height, zIndex: 40, width: PANEL.width, boxSizing: "border-box", padding: 24, borderRadius: 22, background: "#FFFFFF", boxShadow: "0 32px 70px -24px rgba(23,24,44,.38),0 0 0 1px rgba(23,24,44,.07)", overflowY: "auto", display: "flex", flexDirection: "column", gap: 14 }}>
            <button type="button" className={cx("gm-x")} onClick={() => setPicked("")} aria-label="Close details" style={{ alignSelf: "flex-end" }}>×</button>
            <h2 style={{ margin: 0, fontSize: 22, fontWeight: 600, lineHeight: 1.2 }}>{selected.label}</h2>
            {SECTIONS.map(([key, title]) => {
              const items = lines(selected.detail?.[key]);
              return items.length > 0 && (
                <section key={key} aria-label={title}>
                  <h3 style={{ margin: "0 0 4px", fontSize: 12, textTransform: "uppercase", letterSpacing: ".6px", color: "#56586D" }}>{title}</h3>
                  <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13.5, lineHeight: 1.5 }}>{items.map((item) => <li key={item}>{item}</li>)}</ul>
                </section>
              );
            })}
            {typeof selected.detail?.note === "string" && <p style={{ margin: 0, fontSize: 12.5, color: "#56586D" }}>{selected.detail.note}</p>}
            <button type="button" className={shellClass("lc-primary")} onClick={() => void choose()} disabled={busy} data-no-motion
              style={{ height: 46, border: 0, borderRadius: 23, background: "#4A43E0", color: "#FFFFFF", fontWeight: 700, cursor: "pointer" }}>
              Make this my goal →
            </button>
          </aside>
        )}
      </div>
    </main>
  );
}
