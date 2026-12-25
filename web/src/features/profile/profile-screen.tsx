"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { MemoryPanel } from "@/components/shell/memory-panel";
import { buttonClass } from "@/components/ui/button";
import { ErrorState } from "@/components/ui/states";
import { PageSkeleton } from "@/components/ui/skeleton";
import { useApi } from "@/hooks/use-api";
import { ROUTES } from "@/lib/constants";
import type { User } from "@/types/core";
import { AcademicTab } from "./academic-tab";
import { Banner } from "./banner";
import { detailsOf, initialsOf, type Details } from "./details";
import { FolderTabs } from "./folder-tabs";
import { PersonalTab } from "./personal-tab";
import { loadPhoto, storePhoto } from "./photo";
import { PreferencesTab } from "./preferences-tab";
import { saveSection, type ProfileData } from "./saved";
import { Avatar } from "./ui";

const TABS = [
  { id: "personal", label: "Personal details" },
  { id: "prefs", label: "Preferences" },
  { id: "academic", label: "Academic details" },
  { id: "buddy", label: "What Polaris knows" },
] as const;
type TabId = (typeof TABS)[number]["id"];

/** The signed-in student's profile: a header, and folder tabs for their details, preferences and what Buddy remembers. */
export function ProfileScreen() {
  const me = useApi<User>("/api/me");
  const [tab, setTab] = useState<TabId>("personal");
  const stored = useApi<ProfileData>("/api/me/profile");
  const [saved, setSaved] = useState<Partial<Details> | null>(null);
  const [photo, setPhoto] = useState("");
  const photoRef = useRef("");
  const user = me.data;
  const studentId = user?.studentId;
  useEffect(() => {
    photoRef.current = photo;
  }, [photo]);
  // The saved photo for this student, kept in this browser.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (studentId) setPhoto(loadPhoto(studentId));
  }, [studentId]);
  // Release the preview URL for the photo when leaving the page.
  useEffect(() => () => {
    if (photoRef.current.startsWith("blob:")) URL.revokeObjectURL(photoRef.current);
  }, []);

  if (me.error) return <ErrorState message={me.error} onRetry={me.retry} />;
  if (!user || (!stored.data && !stored.failure)) return <PageSkeleton tabs={4} body="detail" />;

  const details = detailsOf(user, saved ?? (stored.data?.details as Partial<Details>) ?? {});
  const initials = initialsOf(details.name) || user.initials;

  function save(next: Details, nextPhoto: string) {
    setSaved(next);
    void saveSection("details", next, "Profile").then((ok) => ok && window.dispatchEvent(new Event("buddy:changed")));
    if (photo.startsWith("blob:") && photo !== nextPhoto) URL.revokeObjectURL(photo);
    setPhoto(nextPhoto);
    if (nextPhoto === photo || !user) return;
    void storePhoto(user.studentId, nextPhoto).then((kept) => {
      if (kept === nextPhoto) return;
      if (nextPhoto.startsWith("blob:")) URL.revokeObjectURL(nextPhoto);
      setPhoto((now) => (now === nextPhoto ? kept : now));
    });
  }

  return (
    <div className="rise grid grid-cols-1 gap-4">
      <Banner label="Profile summary">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-4">
          <Avatar photo={photo} initials={initials} name={details.name} size={92} className="ring-[3px] ring-white" />
          <div className="min-w-0 flex-1 basis-80">
            <h1 className="text-[38px] leading-[44px] font-extrabold text-ink">{details.name}</h1>
            <p className="mt-1 text-sm font-semibold text-sub">{[user.university, user.programme].filter(Boolean).join(" · ")}</p>
            <div className="mt-2.5 flex flex-wrap gap-2">
              <Tag>Semester {user.semester}</Tag>
              <Tag>Roll no. {user.rollNumber}</Tag>
              <Tag>Goal: {user.goal.title}</Tag>
            </div>
          </div>
          <Link href={ROUTES.dashboard} className={buttonClass({ variant: "ghost" })}><ArrowLeft aria-hidden className="size-4" />Back to dashboard</Link>
        </div>
      </Banner>

      <div className="-mt-6 min-w-0">
        <FolderTabs label="Profile sections" idBase="profile" tabs={TABS} value={tab} onChange={setTab}>
          {tab === "personal" && <PersonalTab details={details} photo={photo} initials={initials} onSave={save} />}
          {tab === "prefs" && <PreferencesTab />}
          {tab === "academic" && <AcademicTab user={user} />}
          {tab === "buddy" && <MemoryPanel />}
        </FolderTabs>
      </div>
    </div>
  );
}

function Tag({ children }: { children: React.ReactNode }) {
  return <span className="inline-flex min-h-[26px] items-center rounded-full bg-white/85 px-2.5 text-xs font-semibold text-text">{children}</span>;
}
