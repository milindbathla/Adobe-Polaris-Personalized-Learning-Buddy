"use client";

import { ArrowUp, CircleHelp } from "lucide-react";
import { BuddyMark } from "@/components/ui/buddy-mark";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { AccountMenu } from "./account-menu";
import { HelpDrawer } from "./help-drawer";
import { NotificationsBell } from "./notifications";
import { buddyReplying } from "@/features/ask-buddy/ask-buddy";
import { askBuddy, type BuddyScreen } from "@/lib/buddy";
import { cn } from "@/lib/cn";
import { APP_NAME, ROUTES } from "@/lib/constants";
import { UploadStatus } from "./upload-status";
import { StudyTimer } from "./study-timer";

const ROUND = "relative grid size-10 place-items-center rounded-full bg-fill text-ink hover:bg-hover";

/** The Ask box: sends the text to the Ask Polaris modal. */
function AskPill({ arriving, screen }: { arriving: boolean; screen?: BuddyScreen }) {
  const [text, setText] = useState("");
  const send = () => {
    const kept = buddyReplying();
    askBuddy({ text: text.trim() || undefined, screen });
    if (!kept) setText("");
  };
  return (
    <form onSubmit={(e) => { e.preventDefault(); send(); }}
      className={cn("hidden h-10 w-[min(380px,32vw)] items-center gap-2.5 rounded-full border border-transparent bg-fill pr-[5px] pl-3.5 text-muted focus-within:border-[#c9d6ff] focus-within:bg-surface focus-within:shadow-[0_0_0_3px_rgba(59,99,251,0.12)] min-[900px]:flex", arriving && "ask-pill-in")}>
      <BuddyMark aria-hidden className={cn("size-[18px] shrink-0", arriving && "ask-pill-spark")} />
      <input aria-label="Ask Polaris" placeholder="Ask Polaris to plan or move things" value={text} autoComplete="off" onChange={(e) => setText(e.target.value)}
        className="min-w-0 flex-1 bg-transparent text-[15px] text-text outline-none placeholder:text-muted" />
      <button type="submit" aria-label="Send to Polaris" className="grid size-[30px] shrink-0 place-items-center rounded-full bg-ink text-white hover:bg-[#3b3b3b]">
        <ArrowUp aria-hidden className="size-4" />
      </button>
    </form>
  );
}

export function TopBar() {
  const [help, setHelp] = useState(false);
  // The dashboard has its own Ask box.
  const pathname = usePathname();
  const onDashboard = pathname.startsWith(ROUTES.dashboard);
  // The pill makes its entrance only when you leave the dashboard (where it is hidden), not on every page.
  const [seen, setSeen] = useState(pathname);
  const [arriving, setArriving] = useState(false);
  if (seen !== pathname) {
    setSeen(pathname);
    setArriving(seen.startsWith(ROUTES.dashboard) && !onDashboard);
  }
  return (
    <header className="sticky top-0 z-40 flex h-16 shrink-0 items-center gap-3 bg-surface px-5">
      <Link href={ROUTES.dashboard} aria-label={`${APP_NAME} home`} className="mr-auto flex items-center gap-3">
        {/* eslint-disable-next-line @next/next/no-img-element -- local logo */}
        <img src="/images/polaris-logo.png" alt="" aria-hidden className="size-9 object-contain" />
        <span className="text-[21px] font-extrabold tracking-[-0.01em] text-ink max-sm:[header:has([data-timer-on])_&]:hidden">{APP_NAME}</span>
      </Link>
      {!onDashboard && <AskPill arriving={arriving} screen={pathname === ROUTES.roadmap ? "PLAN" : undefined} />}
      <UploadStatus />
      <StudyTimer />
      {/* Opens the Ask Polaris modal from any page. Icon only on narrow screens. */}
      <button type="button" aria-label="Ask Polaris" aria-haspopup="dialog" onClick={() => askBuddy()}
        className="flex h-10 min-w-10 shrink-0 items-center justify-center gap-2 rounded-full bg-fill text-[15px] font-semibold text-ink hover:bg-hover min-[900px]:px-4">
        <BuddyMark aria-hidden className="size-[18px]" /><span className="max-[899px]:hidden">Polaris</span>
      </button>
      <button type="button" aria-label="Help" aria-haspopup="dialog" aria-expanded={help} data-help-toggle onClick={() => setHelp(!help)} className={cn(ROUND, "max-md:hidden")}>
        <CircleHelp aria-hidden className="size-[20px]" />
      </button>
      <NotificationsBell className={ROUND} />
      <AccountMenu onHelp={() => setHelp(true)} />
      {help && <HelpDrawer onClose={() => setHelp(false)} />}
    </header>
  );
}
