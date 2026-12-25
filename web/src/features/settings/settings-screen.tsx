"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Banner } from "@/features/profile/banner";
import { FolderTabs } from "@/features/profile/folder-tabs";
import { ExperienceSection } from "./experience-section";
import { LogoutSection } from "./logout-section";
import { PrivacySection, SupportSection } from "./privacy-section";

const TABS = [
  { id: "experience", label: "Experience" },
  { id: "privacy", label: "Privacy control" },
  { id: "support", label: "Support" },
] as const;
type TabId = (typeof TABS)[number]["id"];

/** Settings: account, appearance and accessibility, privacy and support as folder tabs; Log out is a button in the banner. */
export function SettingsScreen() {
  const [tab, setTab] = useState<TabId>("experience");
  const logoutDialog = useRef<HTMLDialogElement>(null);

  return (
    <div className="rise grid grid-cols-1 gap-4">
      <Banner label="Settings" className="pb-3!">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-[38px] leading-[44px] font-extrabold text-ink">Settings</h1>
            <p className="mt-1.5 text-[15px] text-sub">Manage your experience and privacy.</p>
          </div>
          <Button variant="secondary" aria-haspopup="dialog" onClick={() => logoutDialog.current?.showModal()}>Log out</Button>
        </div>
      </Banner>
      <div className="-mt-6 min-w-0">
        <FolderTabs label="Settings sections" idBase="settings" tabs={TABS} value={tab} onChange={setTab}>
          {tab === "experience" && <ExperienceSection />}
          {tab === "privacy" && <PrivacySection />}
          {tab === "support" && <SupportSection />}
        </FolderTabs>
      </div>
      <dialog ref={logoutDialog} aria-label="Log out" className="m-auto w-[min(520px,calc(100vw-32px))] overscroll-contain rounded-2xl bg-surface text-text shadow-xl backdrop:bg-black/40">
        <LogoutSection onCancel={() => logoutDialog.current?.close()} />
      </dialog>
    </div>
  );
}
