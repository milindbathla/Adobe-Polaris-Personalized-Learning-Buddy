"use client";

import { useEffect, useState } from "react";
import type { ProfileData } from "@/features/profile/saved";
import { useApi } from "@/hooks/use-api";
import { persist, type Saved } from "./data";
import { OnboardingFrame, Question } from "../welcome/frame";
import { readStore, useHydrated } from "../welcome/storage";
import { ROUTES } from "@/lib/constants";
import { Journey } from "./journey";
import "./academics.css";

export function Academics() {
  const hydrated = useHydrated();
  const stored = useApi<ProfileData>("/api/me/profile");
  const [restored, setRestored] = useState(false);
  // A new browser session has nothing in sessionStorage: start from what the account saved.
  useEffect(() => {
    const journey = stored.data?.journey as Saved | undefined;
    if (!journey || readStore("aj", null)) return;
    persist(journey);
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setRestored(true);
  }, [stored.data]);
  return (
    <OnboardingFrame
      back={[
        { num: "01", label: "Sign up", aria: "01 Sign up, go back", href: ROUTES.signup, width: "94%", offset: -2, color: "#D3D5E1" },
        { num: "02", label: "Welcome", aria: "02 Welcome, go back", href: ROUTES.onboard.welcome, width: "96%", offset: 90, color: "#DDDFE8" },
      ]}
      num="03"
      name="Academic details"
      offset={182}
      cardClassName="obac-aj-paper"
    >
      <Question>Academic details</Question>
      {/* Remounts once after hydration so saved answers load from sessionStorage. */}
      <Journey key={restored ? "account" : hydrated ? "stored" : "blank"} stored={hydrated} />
    </OnboardingFrame>
  );
}
