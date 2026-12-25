import type { Metadata } from "next";
import { AddGoal } from "@/features/goals/add-goal";

export const metadata: Metadata = { title: "Add a goal" };

export default function AddGoalPage() {
  return <AddGoal />;
}
