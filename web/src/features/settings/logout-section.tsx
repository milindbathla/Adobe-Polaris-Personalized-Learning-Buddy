"use client";

import { LogOut } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { toast } from "@/components/ui/toast";
import { ROUTES } from "@/lib/constants";

/** Ends the session; a full load so no other student's data stays in the page (same as the sidebar's Log out). */
async function logOut() {
  const res = await fetch("/api/auth/logout", { method: "POST" });
  if (!res.ok) throw new Error(`Log out failed (${res.status})`);
  sessionStorage.clear();
  window.location.assign(ROUTES.login);
}

export function LogoutSection({ onCancel }: { onCancel: () => void }) {
  const [busy, setBusy] = useState(false);

  async function confirm() {
    setBusy(true);
    try {
      await logOut();
    } catch {
      toast.error("Couldn’t log you out. Check your connection and try again.");
      setBusy(false);
    }
  }

  return (
    <div className="max-w-[460px] p-[38px] text-center">
      <div aria-hidden className="mx-auto grid size-16 place-items-center rounded-full bg-fill text-ink"><LogOut className="size-7" /></div>
      <h2 className="mt-[18px] mb-1.5 text-[22px] font-extrabold text-ink">Log out of Polaris?</h2>
      <p className="mb-6 text-[15px] leading-[21px] text-muted">You can always sign back in. Your progress and notes are saved to your account.</p>
      <div className="flex justify-center gap-2.5">
        <Button variant="secondary" onClick={onCancel} disabled={busy}>Cancel</Button>
        <Button variant="accent"  onClick={confirm} disabled={busy}>{busy ? "Logging out…" : "Log out"}</Button>
      </div>
    </div>
  );
}
