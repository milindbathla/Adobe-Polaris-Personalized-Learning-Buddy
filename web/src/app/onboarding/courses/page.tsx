import type { Metadata } from "next";
import { CoursesStep } from "@/features/onboarding/courses/courses-step";

export const metadata: Metadata = { title: "Current courses" };

export default function OnboardingCoursesPage() {
  return <CoursesStep />;
}
