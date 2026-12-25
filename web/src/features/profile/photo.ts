/**
 * The profile photo is kept in this browser only, per student id: no service stores pictures (no PII leaves the
 * device). It is shrunk to a small square JPEG first so it fits in localStorage.
 */
import { useSyncExternalStore } from "react";

const key = (studentId: string) => `compass:photo:${studentId}`;
const SIDE = 256;
const CHANGED = "compass:photo-changed";

/** The saved photo for the student, live: the sidebar picture updates the moment the profile saves a new one. */
export function usePhoto(studentId: string | undefined): string {
  return useSyncExternalStore(
    (notify) => {
      window.addEventListener(CHANGED, notify);
      window.addEventListener("storage", notify);
      return () => { window.removeEventListener(CHANGED, notify); window.removeEventListener("storage", notify); };
    },
    () => (studentId ? loadPhoto(studentId) : ""),
    () => "",
  );
}

export function loadPhoto(studentId: string): string {
  try {
    return localStorage.getItem(key(studentId)) ?? "";
  } catch {
    return "";
  }
}

/** Saves `url` (a picked file's object URL) for the student, or forgets the photo when `url` is empty. */
export async function storePhoto(studentId: string, url: string): Promise<string> {
  try {
    if (!url) {
      localStorage.removeItem(key(studentId));
      window.dispatchEvent(new Event(CHANGED));
      return "";
    }
    const data = await shrink(url);
    localStorage.setItem(key(studentId), data);
    window.dispatchEvent(new Event(CHANGED));
    return data;
  } catch {
    return url; // storage full or blocked: the photo still shows until the page is left
  }
}

async function shrink(url: string): Promise<string> {
  const img = new Image();
  img.src = url;
  await img.decode();
  const crop = Math.min(img.naturalWidth, img.naturalHeight);
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = SIDE;
  canvas.getContext("2d")!.drawImage(img, (img.naturalWidth - crop) / 2, (img.naturalHeight - crop) / 2, crop, crop, 0, 0, SIDE, SIDE);
  return canvas.toDataURL("image/jpeg", 0.86);
}
