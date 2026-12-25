"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import type { OnboardingView } from "@/types/onboarding";

export type Goal = { name: string | null; kind: string | null };
export type Reply = { question_id: string; selected: string[]; other_text?: string; value?: string };

const message = (e: unknown) => (e instanceof ApiError && e.detail ? e.detail : "Couldn’t reach Polaris. Check your connection and try again.");

/** The onboarding session on the backend: the question it is on, and calls that move it. */
export function useOnboarding() {
  const [view, setView] = useState<OnboardingView | null>(null);
  const [goal, setGoal] = useState<Goal | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");

  /** Runs one call; true when it worked. */
  const run = useCallback(async (call: () => Promise<boolean | void>) => {
    setBusy(true);
    setError("");
    let leaving = false;
    try {
      leaving = (await call()) === true;
      return true;
    } catch (e) {
      // Nothing to continue from: the academic details come first. Already onboarded: the dashboard is next.
      if (e instanceof ApiError && e.code === "NOT_STARTED") window.location.assign(ROUTES.onboard.academics);
      else if (e instanceof ApiError && e.code === "ALREADY_ONBOARDED") {
        leaving = true;
        window.location.assign(ROUTES.dashboard);
      } else setError(message(e));
      return false;
    } finally {
      // Stay busy while the browser moves to the dashboard, so the button can't be pressed again meanwhile.
      if (!leaving) setBusy(false);
    }
  }, []);

  const load = useCallback(() => run(async () => {
    const r = await api<{ view: OnboardingView; goal: Goal | null }>("/api/onboarding");
    setView(r.view);
    setGoal(r.goal);
  }), [run]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const answer = useCallback((reply: Reply) => run(async () => {
    const next = await api<OnboardingView>("/api/onboarding/answer", { method: "POST", body: JSON.stringify(reply) });
    if (!next.done) return setView(next);
    window.location.assign(ROUTES.dashboard);
    return true;
  }), [run]);

  /** Re-asks an earlier question. */
  const edit = useCallback((questionId: string) => run(async () => {
    setView(await api<OnboardingView>("/api/onboarding/edit", { method: "POST", body: JSON.stringify({ question_id: questionId }) }));
  }), [run]);

  return { view, goal, busy, error, answer, edit, load };
}
