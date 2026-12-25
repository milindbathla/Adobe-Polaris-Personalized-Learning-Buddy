import type { Metadata } from "next";
import { RoadmapScreen } from "@/features/roadmap/roadmap-screen";

export const metadata: Metadata = { title: "Goals" };

export default async function RoadmapPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const query = await searchParams;
  return <RoadmapScreen editCourses={query.edit === "courses"} addGoal={query.add === "goal"} />;
}
