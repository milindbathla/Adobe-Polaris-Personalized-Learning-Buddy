"use client";

import Image from "next/image";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { type ProfileData, saveSection } from "@/features/profile/saved";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import { OnboardingFrame, Question } from "../welcome/frame";
import { readStore, useHydrated, writeStore } from "../welcome/storage";
import "./aim.css";

const AIMS = [
  "Ace my exams",
  "Work towards a career goal",
  "Get a placement",
  "Acquire new skills",
  "Keep up with coursework",
  "Plan my semesters",
  "Prepare for higher studies",
  "Just exploring for now",
];

export function Aim({ exploring }: { exploring?: boolean }) {
  const router = useRouter();
  const hydrated = useHydrated();
  const stored = useApi<ProfileData>("/api/me/profile");
  const saved = stored.data?.aims as { picked?: string[]; note?: string } | undefined;
  const [picked, setPicked] = useState<string[] | null>(null);
  const aims = picked ?? (hydrated ? readStore<string[] | null>("aims", null) : null) ?? saved?.picked ?? [];

  /** Lines already sent from the box, and what is still in it. */
  const [added, setAdded] = useState<string[] | null>(null);
  const [typed, setDraft] = useState<string | null>(null);
  // A saved note comes back in the box, so it can still be read and changed.
  const draft = typed ?? saved?.note ?? "";
  const sent = added ?? [];
  const note = [...sent, draft.trim()].filter(Boolean).join("; ").slice(0, 500);
  const done = !draft.trim() && (aims.length > 0 || sent.length > 0);
  /** Kept on the account; onboarding goes on even if saving fails. Nothing is written unless the saved answers were read. */
  const keep = () => {
    if (stored.data && (saved || aims.length || note.trim())) void saveSection("aims", { picked: aims, note: note.trim() });
  };

  const [failed, setFailed] = useState("");
  /** A student exploring goals goes on to the goal questions; someone still signing up gives academic details first. */
  const next = async () => {
    setFailed("");
    try {
      await api("/api/onboarding/explore", { method: "POST" });
      window.location.assign(ROUTES.onboard.about);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return router.push(ROUTES.onboard.academics);
      setFailed(e instanceof ApiError && e.detail ? e.detail : "Couldn’t open the goal questions. Try again.");
    }
  };

  const toggle = (aim: string) => {
    const next = aims.includes(aim) ? aims.filter((a) => a !== aim) : [...aims, aim];
    writeStore("aims", next);
    setPicked(next);
  };

  return (
    <OnboardingFrame
      back={exploring ? [{ num: "01", label: "Dashboard", aria: "01 Dashboard, go back", href: ROUTES.dashboard, width: "98%", offset: 8, color: "#E8E9F0" }] : [
        { num: "01", label: "Sign up", aria: "01 Sign up, go back", href: ROUTES.signup, width: "96%", offset: 8, color: "#DDDFE8" },
        { num: "02", label: "Welcome", aria: "02 Welcome, go back", href: ROUTES.onboard.welcome, width: "98%", offset: 100, color: "#E8E9F0" },
      ]}
      num={exploring ? "02" : "03"}
      name="Aim"
      offset={exploring ? 100 : 192}
    >
      <Question>What is your aim for using this platform ?</Question>

      <div className="obaim-bottom">
        <fieldset className="obaim-aims" disabled={stored.loading}>
          <legend>
            <Image src="/images/polaris-star.png" alt="" aria-hidden="true" width={14} height={14} />
            Suggested aims · pick any that fit
          </legend>
          <div>
            {AIMS.map((aim) => (
              <label key={aim} className="obaim-chip">
                <input type="checkbox" name="aim" checked={aims.includes(aim)} onChange={() => toggle(aim)} />
                <span>{aim}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <form
          className="obaim-answer"
          onSubmit={(e) => {
            e.preventDefault();
            if (done) {
              keep();
              void next();
            } else if (draft.trim()) {
              setAdded([...sent, draft.trim()]);
              setDraft("");
            }
          }}
        >
          <input type="text" name="aim-note" autoComplete="off" aria-label="Your answer" placeholder={added?.length ? "Add more, or confirm with Done" : "Or tell me in your own words"} maxLength={500} disabled={stored.loading} value={draft} onChange={(e) => setDraft(e.target.value)} />
          <button type="submit" className="obaim-send obwf-primary" disabled={stored.loading} data-no-motion>
            {done ? "Done" : "Send"}
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={done ? 2.6 : 2.4} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d={done ? "M5 12.5l4.5 4.5L19 7.5" : "M5 12h14M13 6l6 6-6 6"} />
            </svg>
          </button>
        </form>
        {failed && <p role="alert">{failed}</p>}
        <p className="obaim-sr" role="status">{added?.length && !typed ? "Added. Add more, or confirm with Done." : ""}</p>

        <div className="obaim-actions">
          <button type="button" className="obwf-skip" onClick={() => void next()}>
            Skip for now
          </button>
          <button type="button" className={`obwf-cta obwf-primary`} onClick={() => { keep(); void next(); }} data-no-motion>
            Continue <span aria-hidden="true">→</span>
          </button>
        </div>
      </div>
    </OnboardingFrame>
  );
}
