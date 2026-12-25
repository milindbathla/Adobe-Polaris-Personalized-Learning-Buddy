import Link from "next/link";
import type { ReactNode } from "react";
import { ROUTES } from "@/lib/constants";
import "./shell.css";

export const shellClass = (names: string) => names.split(" ").map((name) => `obf-${name}`).join(" ");
const cx = shellClass;

const PAGE_BACKGROUND =
  "radial-gradient(55% 60% at 8% 6%,rgba(124,77,255,.30) 0,rgba(124,77,255,0) 70%),radial-gradient(45% 50% at 92% 12%,rgba(217,80,156,.20) 0,rgba(217,80,156,0) 70%),radial-gradient(55% 55% at 90% 96%,rgba(255,138,76,.24) 0,rgba(255,138,76,0) 70%),radial-gradient(40% 45% at 30% 100%,rgba(74,67,224,.16) 0,rgba(74,67,224,0) 70%),linear-gradient(160deg,#E7E6F6 0%,#E4E5EE 48%,#EDE7F0 100%)";

const STEPS = [
  { label: "Sign up", href: ROUTES.signup, back: "Back to sign up" },
  { label: "Welcome", href: ROUTES.onboard.welcome, back: "Back to welcome" },
  { label: "Aim", href: ROUTES.onboard.aim, back: "Back to your aim" },
  { label: "Academic details", href: ROUTES.onboard.academics, back: "Back to academic details" },
  { label: "Getting to know you", href: ROUTES.onboard.about, back: "Back to getting to know you" },
  { label: "Your goal", href: ROUTES.onboard.goal, back: "Back to your goal" },
];

/** A student exploring goals already has an account: the sign-up steps are closed to them, so the stack starts at the dashboard. */
const EXPLORE_STEPS = [{ label: "Dashboard", href: ROUTES.dashboard, back: "Back to dashboard" }, STEPS[2], STEPS[4], STEPS[5]];

const LAYERS = [
  { width: "94%", color: "#D3D5E1" },
  { width: "96%", color: "#DDDFE8" },
  { width: "98%", color: "#E8E9F0" },
];

const CURVE = "M0 0H6C17 0 23 3 31 11L56 46C62 55 67 60 76 60H0Z";

function TabCurve({ height, fill }: { height: number; fill: string }) {
  return (
    <svg aria-hidden="true" width="46" height={height} viewBox="0 0 76 60" preserveAspectRatio="none" style={{ display: "block", flex: "none", marginLeft: -1 }}>
      <path d={CURVE} fill={fill} />
    </svg>
  );
}

const number = (index: number) => String(index + 1).padStart(2, "0");

/**
 * The folder-stack page: earlier steps behind, the current step as the front card.
 * `step` is the 0-based position in STEPS; `offset` is the left margin of the first full tab.
 */
export function FolderShell({ step: signupStep, exploring, offset, cardClassName, cardStyle, full, children }: {
  step: number;
  exploring?: boolean;
  /** Grow the current card to fill the screen (the earlier folder layers fade away). */
  full?: boolean;
  offset: number;
  cardClassName?: string;
  cardStyle: React.CSSProperties;
  children: ReactNode;
}) {
  const steps = exploring ? EXPLORE_STEPS : STEPS;
  const step = exploring ? EXPLORE_STEPS.indexOf(STEPS[signupStep]) : signupStep;
  const layers = LAYERS.slice(-Math.min(step, LAYERS.length));
  const firstTab = step - layers.length;
  return (
    <main
      className={cx(`root stk-grain${full ? " full" : ""}`)}
      style={{ minHeight: "100dvh", boxSizing: "border-box", padding: "24px 80px", background: PAGE_BACKGROUND, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center" }}
    >
      <div className={cx("stk-hf")} style={{ width: "100%", maxWidth: 1024, height: 800, zoom: 0.81, display: "flex", flexDirection: "column" }}>
        <nav aria-label="Completed onboarding steps" style={{ display: "contents" }}>
          {layers.map((layer, i) => {
            const item = steps[firstTab + i];
            return (
              <div key={item.label} className={cx("stk-l")} style={{ width: layer.width }}>
                {i === 0 && firstTab > 0 && (
                  <ol className={cx("stk-mini")} aria-label="Earlier steps">
                    {steps.slice(0, firstTab).map((early, n) => (
                      <li key={early.label}>
                        <Link href={early.href} aria-label={early.back} title={early.label} data-no-motion>{number(n)}</Link>
                      </li>
                    ))}
                  </ol>
                )}
                <div className={cx("stk-tw")} style={{ marginLeft: offset + i * 92 }}>
                  <Link className={cx("stk-tab")} href={item.href} aria-label={item.back} style={{ background: layer.color }} data-no-motion>
                    <span className={cx("stk-num")}>{number(firstTab + i)}</span>
                    {item.label}
                  </Link>
                  <TabCurve height={34} fill={layer.color} />
                </div>
                <Link className={cx("stk-b")} href={item.href} tabIndex={-1} aria-hidden="true" style={{ background: layer.color }} data-no-motion />
              </div>
            );
          })}
        </nav>
        <div className={cx("rise")} style={{ position: "relative", flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>
          <div className={cx("stk-fw")} style={{ marginLeft: offset + layers.length * 92 }} aria-current="step">
            <div className={cx("stk-active")}>
              <p><span className={cx("stk-n")}>{number(step)}</span>{steps[step].label}</p>
            </div>
            <TabCurve height={44} fill="#FFFFFF" />
          </div>
          <section
            aria-labelledby="q"
            className={`${cx("stk-card")} ${cardClassName ?? ""}`}
            style={{ position: "relative", flex: 1, minHeight: 0, boxSizing: "border-box", borderRadius: "0 26px 26px 26px", backgroundColor: "#FFFFFF", display: "flex", flexDirection: "column", ...cardStyle }}
          >
            {children}
          </section>
        </div>
      </div>
    </main>
  );
}
