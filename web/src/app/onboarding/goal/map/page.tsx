import type { Metadata } from "next";
import { GoalMapScreen } from "@/features/onboarding/goal-map/goal-map-screen";

export const metadata: Metadata = { title: "Goal map" };

export default function GoalMapPage() {
  return <GoalMapScreen />;
}
