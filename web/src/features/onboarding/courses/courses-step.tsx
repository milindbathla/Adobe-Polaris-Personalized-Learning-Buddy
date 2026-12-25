"use client";

import { useEffect } from "react";
import { CurrentCourses } from "@/features/courses/current-courses";
import { useApi } from "@/hooks/use-api";
import type { Registration } from "@/server/backend/registration";
import { ROUTES } from "@/lib/constants";
import { OnboardingFrame, Question } from "../welcome/frame";

/** After the goal, before its topic ratings (/goals/rate). Asked only while the student's semester is under way past its registration days (its courses are
 *  then fixed, so they are needed now). At any other time this step passes straight on: the courses are edited later
 *  on Goals. */
export function CoursesStep() {
  const reg = useApi<Registration>("/api/courses/registration");
  // the goal's first check comes next: rate what they know of its skills (this term's courses are left out of that
  // list, so they are asked first), then the roadmap
  const next = () => window.location.assign(`${ROUTES.rateTopics}?next=${ROUTES.onboard.roadmap}`);
  const needed = reg.data ? reg.data.window?.state === "locked" && reg.data.courses.length === 0 : null;
  useEffect(() => { if (needed === false) next(); }, [needed]);
  if (!needed) return null;
  return (
    <OnboardingFrame
      back={[{ num: "01", label: "Your goal", aria: "01 Your goal, go back", href: ROUTES.onboard.goal, width: "98%", offset: 8, color: "#E8E9F0" }]}
      num="02" name="Current courses" offset={100}
    >
      <Question>Which courses are you taking this semester?</Question>
      <div style={{ flex: 1, minHeight: 0, overflow: "auto" }}><CurrentCourses onboarding onSaved={next} /></div>
      <span style={{ fontSize: 14 }}>The semester is under way, so your courses are needed to continue.</span>
    </OnboardingFrame>
  );
}
