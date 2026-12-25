"use client";

import { type ReactNode, useEffect, useRef } from "react";
import { createPortal } from "react-dom";
import { particleOrb } from "./particle-orb";
import "./goal.css";

const cx = (names: string) => names.split(" ").map((name) => `obg-${name}`).join(" ");

/** How long the burst and the melt play before the next screen is loaded. */
const LEAVE_MS = 1700;

/** "You've found your direction": the goal with its orb. `children` is the footer; set `leaving` to go on to `to`. */
export function Celebration({ goal, leaving, to, children }: { goal: string; leaving: boolean; to: string; children: ReactNode }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const anchor = useRef<HTMLDivElement>(null);
  const orb = useRef<ReturnType<typeof particleOrb> | null>(null);
  useEffect(() => {
    if (!canvas.current || !anchor.current) return;
    orb.current = particleOrb(canvas.current, anchor.current);
    return () => orb.current?.destroy();
  }, []);

  // Accepted: burst, melt into the next screen's colour, then go there. A timer, so a hidden tab still moves on.
  useEffect(() => {
    if (!leaving) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!still) orb.current?.burst();
    const timer = window.setTimeout(() => window.location.replace(to), still ? 0 : LEAVE_MS);
    // coming back with the browser's Back button must not show the melted page
    const restored = (e: PageTransitionEvent) => { if (e.persisted) window.location.reload(); };
    window.addEventListener("pageshow", restored);
    return () => { window.clearTimeout(timer); window.removeEventListener("pageshow", restored); };
  }, [leaving, to]);

  return (
    <>
      <div className={cx("cel")} style={{ padding: "34px 52px 30px" }}>
        <div className={cx("cel-bloom")} aria-hidden="true">
          {["b1", "b2", "b3", "b4"].map((blob) => <span key={blob} className={cx(`cel-blob ${blob}`)} />)}
        </div>
        <h1 id="q" className={cx("cel-h")}>
          <span>You’ve</span> <span>found</span> <span>your</span> <span>direction.</span>
          <br />
          <span className={cx("l2")}>Now let’s make it happen.</span>
        </h1>
        <div className={cx("cel-stage")}>
          <div ref={anchor} className={cx("cel-form")} aria-hidden="true" />
          <p className={cx("cel-eb")}>Your goal</p>
          <p className={cx(goal.length > 30 ? "cel-goal cel-long" : "cel-goal")}>{goal}</p>
        </div>
        <div className={cx("cel-foot")}>{children}</div>
        <canvas ref={canvas} className={cx(leaving ? "cel-orbs cel-burst" : "cel-orbs")} aria-hidden="true" />
      </div>
      {leaving && createPortal(<div className={cx("veil")} aria-hidden="true" />, document.body)}
    </>
  );
}
