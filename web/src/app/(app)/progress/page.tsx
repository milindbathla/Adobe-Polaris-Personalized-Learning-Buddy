import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/ui/skeleton";
import { ProgressScreen } from "@/features/progress/progress-screen";

const PERIOD: Record<string, string> = { month: "This month", year: "This year", overall: "Overall" };

/** A title per view ("This month · Progress", "Skill gaps · Progress"). */
export async function generateMetadata({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }): Promise<Metadata> {
  const q = await searchParams;
  const view = q.tab === "gaps" ? "Skill gaps" : PERIOD[typeof q.period === "string" ? q.period : ""] ?? "This semester";
  return { title: `${view} · Progress` };
}

export default function ProgressPage() {
  return (
    <Suspense fallback={<PageSkeleton body="cards" />}>
      <ProgressScreen />
    </Suspense>
  );
}
