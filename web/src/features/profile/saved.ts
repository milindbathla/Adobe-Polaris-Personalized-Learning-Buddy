import { notify } from "@/components/ui/toast";
import { api } from "@/lib/api";
import type { ProfileData, ProfileKey } from "@/server/accounts/profile-data";

export type { ProfileData };

/** Saves one section to the account; true when it was kept. `what` is named in the toast (no toast without it). */
export async function saveSection(key: ProfileKey, value: unknown, what?: string) {
  try {
    await api("/api/me/profile", { method: "PUT", body: JSON.stringify({ key, value }) });
    if (what) notify(`${what} saved.`, "success");
    return true;
  } catch {
    if (what) notify(`${what} couldn’t be saved. Try again.`);
    return false;
  }
}
