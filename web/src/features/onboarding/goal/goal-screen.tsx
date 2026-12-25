"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import type { OnboardingView } from "@/types/onboarding";
import { FolderShell, shellClass } from "../about/folder-shell";
import { useOnboarding } from "../about/use-onboarding";
import { Celebration } from "./celebration";

/** The goal the student accepted in the chat. "Let's get there" accepts the review, which builds the plan. */
export function GoalScreen({ exploring }: { exploring?: boolean }) {
  const { view: loaded, goal, busy: loading, error: loadError, load } = useOnboarding();
  // The reply to "Let's get there", when it still has something to say.
  const [replied, setReplied] = useState<OnboardingView | null>(null);
  const [accepting, setAccepting] = useState(false);
  const [acceptError, setAcceptError] = useState("");
  const [leaving, setLeaving] = useState(false);
  const view = replied ?? loaded;
  const busy = loading || accepting;
  const error = acceptError || loadError;
  const review = view?.question?.id === "review";

  // Questions still open belong to the chat.
  useEffect(() => {
    if (view?.question && !review) window.location.assign(ROUTES.onboard.about);
  }, [view, review]);

  /** The same call and error handling as useOnboarding().answer, with a different way out on success. */
  async function accept() {
    setAccepting(true);
    setAcceptError("");
    try {
      const next = await api<OnboardingView>("/api/onboarding/answer", { method: "POST", body: JSON.stringify({ question_id: "review", selected: ["build"] }) });
      if (next.done) return setLeaving(true); // stays busy while leaving
      setReplied(next);
    } catch (e) {
      if (e instanceof ApiError && e.code === "NOT_STARTED") window.location.assign(ROUTES.onboard.academics);
      else if (e instanceof ApiError && e.code === "ALREADY_ONBOARDED") return window.location.assign(ROUTES.dashboard);
      else setAcceptError(e instanceof ApiError && e.detail ? e.detail : "Couldn’t reach Polaris. Check your connection and try again.");
    }
    setAccepting(false);
  }

  return (
    <FolderShell exploring={exploring} step={5} offset={162} cardStyle={{ padding: 0 }}>
      <Celebration goal={view ? (goal?.name ?? "Still exploring") : "…"} leaving={leaving} to={exploring ? `${ROUTES.rateTopics}?next=${ROUTES.onboard.roadmap}` : ROUTES.onboard.courses}>
        <div style={{ display: "flex", alignItems: "center", gap: 32 }}>
          <Link className={shellClass("ob-skip")} href={ROUTES.onboard.goalMap} data-no-motion>Explore more Goals</Link>
          {error && <span role="alert">{error}</span>}
          {error && !view && <button type="button" className={shellClass("ob-skip")} onClick={() => void load()} data-no-motion style={{ border: 0, background: "none", padding: 0, cursor: "pointer", fontFamily: "inherit" }}>Try again</button>}
          {view?.notice && <span role="status">{view.notice}</span>}
          {/* The plan needs a programme with a curriculum; the academic details are where it is chosen. */}
          {view?.notice && /programme/i.test(view.notice) && (
            <Link className={shellClass("ob-skip")} href={ROUTES.onboard.academics} data-no-motion>Fix your degree</Link>
          )}
        </div>
        <button type="button" className={shellClass("lc-primary ob-cta")} disabled={busy || !review}
          onClick={() => void accept()} data-no-motion>
          {accepting || (busy && review) ? "Building your plan…" : <>Let’s get there <span aria-hidden="true">→</span></>}
        </button>
      </Celebration>
    </FolderShell>
  );
}
