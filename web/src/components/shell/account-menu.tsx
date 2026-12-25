"use client";

import { CircleHelp, LogOut, Settings, User as UserIcon } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { usePhoto } from "@/features/profile/photo";
import { useApi } from "@/hooks/use-api";
import { ROUTES } from "@/lib/constants";
import type { User } from "@/types/core";
import { logOut } from "./sidebar";

const ITEM = "flex min-h-11 w-full items-center gap-3 rounded-lg px-3 text-left text-base text-text hover:bg-fill";

/** On a phone the sidebar's profile, settings and log out live behind the profile picture. */
export function AccountMenu({ onHelp }: { onHelp: () => void }) {
  const { data: user } = useApi<User>("/api/me");
  const photo = usePhoto(user?.studentId);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);

  return (
    <div ref={box} className="relative md:hidden">
      <button type="button" aria-label="Account menu" aria-expanded={open} aria-haspopup="menu" onClick={() => setOpen(!open)}
        className="grid size-10 place-items-center overflow-hidden rounded-full bg-gradient-to-br from-[#7c8cff] to-[#3b63fb] text-sm font-extrabold text-white">
        {/* eslint-disable-next-line @next/next/no-img-element -- a small data URL kept in this browser */}
        {photo ? <img src={photo} alt="" className="size-full object-cover" /> : (user?.initials ?? <UserIcon aria-hidden className="size-5" />)}
      </button>
      {open && (
        <div role="menu" className="absolute top-12 right-0 z-50 w-60 rounded-xl border border-line bg-surface p-1.5 shadow-[0_12px_32px_rgb(0_0_0/0.16)]">
          {user && (
            <div className="px-3 pt-2 pb-2">
              <b className="block truncate text-sm text-ink">{user.name}</b>
              <span className="block truncate text-[13px] text-muted">{user.email}</span>
            </div>
          )}
          <Link role="menuitem" href={ROUTES.profile} onClick={() => setOpen(false)} className={ITEM}><UserIcon aria-hidden className="size-[18px]" />Profile</Link>
          <Link role="menuitem" href={ROUTES.settings} onClick={() => setOpen(false)} className={ITEM}><Settings aria-hidden className="size-[18px]" />Settings</Link>
          <button type="button" role="menuitem" onClick={() => { setOpen(false); onHelp(); }} className={ITEM}><CircleHelp aria-hidden className="size-[18px]" />Help</button>
          <button type="button" role="menuitem" onClick={logOut} className={ITEM}><LogOut aria-hidden className="size-[18px]" />Log out</button>
        </div>
      )}
    </div>
  );
}
