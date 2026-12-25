"use client";

import Link from "next/link";
import { APP_NAME, ROUTES } from "@/lib/constants";
import { OnboardingFrame, Question } from "./frame";
import { readStore, useHydrated } from "./storage";
import "./welcome.css";

// The wording is part of each picture, so the alt text repeats it.
const CARDS = [
  ["welcome-choose-clarity", "Choose with clarity. Make informed curriculum and career decisions."],
  ["welcome-beat-procrastination", "Beat procrastination. Take the next task and stay on top of your courses."],
  ["welcome-plan-track", "Plan and track progress. Follow a schedule and see how you measure up."],
];

export function Welcome() {
  // The name typed at signup; without one (log in, "Skip for now") the greeting stays unnamed.
  const first = useHydrated() ? readStore("name", "").trim().split(/\s+/)[0] : "";
  return (
    <OnboardingFrame
      back={[{ num: "01", label: "Sign up", aria: "01 Sign up, go back", href: ROUTES.signup, width: "98%", offset: 18, color: "#E8E9F0" }]}
      num="02"
      name="Welcome"
      offset={110}
      cardClassName="obww-card"
    >
      <Question>{first ? `Welcome, ${first}!` : "Welcome!"}</Question>
      <div className="obww-stage">
        <ul aria-label={`What ${APP_NAME} helps you with`} className="obww-cards">
          {CARDS.map(([file, alt]) => (
            <li key={file}>
              {/* eslint-disable-next-line @next/next/no-img-element -- local artwork */}
              <img src={`/images/onboarding/${file}.png`} alt={alt} width={640} height={640} />
            </li>
          ))}
        </ul>
      </div>
      <div className="obww-actions">
        <Link className={`obwf-cta obwf-primary`} href={ROUTES.onboard.academics} data-no-motion>
          Continue{" "} <span aria-hidden="true">→</span>
        </Link>
      </div>
    </OnboardingFrame>
  );
}
