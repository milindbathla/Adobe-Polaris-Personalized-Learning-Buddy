import type { Metadata } from "next";
import { GoalScreen } from "@/features/onboarding/goal/goal-screen";
import { getSession } from "@/server/backend/session";

export const metadata: Metadata = { title: "Your goal" };

export default async function GoalPage() {
  return <GoalScreen exploring={!!(await getSession())?.studentId} />;
}
