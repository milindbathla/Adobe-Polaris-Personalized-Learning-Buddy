"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { useStoredChoice } from "@/features/settings/use-stored-choice";

/** Applies Settings > Experience (theme and text size) to <html>. Light and Default unless the student chose
 *  otherwise. "System" is the light (default) theme on purpose: only "Dark" turns dark mode on. */
/** Log in, sign up and onboarding are drawn with their own fixed light palette (their CSS files), so they stay light. */
export const ALWAYS_LIGHT = /^\/(login|signup|onboarding)(\/|$)/;

export function Appearance() {
  const light = ALWAYS_LIGHT.test(usePathname() ?? "");
  const [theme] = useStoredChoice("theme", "Light");
  const [size] = useStoredChoice("text-size", "Default");
  useEffect(() => {
    document.documentElement.dataset.theme = theme === "Dark" && !light ? "dark" : "light";
  }, [theme, light]);
  useEffect(() => {
    document.documentElement.dataset.textSize = size.toLowerCase();
  }, [size]);
  return null;
}
