import type { Metadata } from "next";
import { AddGoal } from "@/features/goals/add-goal";

export const metadata: Metadata = { title: "Rate your topics" };

/** `?next=` is a path inside the app; anything else goes to the dashboard. */
export default async function RatePage({ searchParams }: { searchParams: Promise<{ next?: string }> }) {
  const { next } = await searchParams;
  return <AddGoal rate={next?.startsWith("/") && !next.startsWith("//") ? next : "/dashboard"} />;
}
