"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { notify } from "@/components/ui/toast";
import { api, ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";

/** Builds the week from the plan and the free slots already saved (replan schedule.requested). It does not change the
 * plan. The study hours are the saved slots' total, so with none saved the slot picker opens instead. */
export function ScheduleNow() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  async function run() {
    setBusy(true);
    try {
      const saved = await api<{ hours: number | null }>("/api/schedule");
      if (saved.hours === null) return void router.push(ROUTES.schedule);
      await api("/api/schedule", { method: "POST", body: JSON.stringify({ windows: [] }) });
      window.dispatchEvent(new Event("buddy:changed"));
    } catch (e) {
      notify(e instanceof ApiError && e.detail ? e.detail : "Couldn’t schedule your week.");
    }
    setBusy(false);
  }
  return <Button type="button" size="sm" variant="accent" className="pointer-events-auto" disabled={busy} onClick={() => void run()}>{busy ? "Scheduling…" : "Schedule now"}</Button>;
}
