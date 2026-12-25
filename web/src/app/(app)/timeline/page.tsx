import type { Metadata } from "next";
import { TimelineScreen } from "@/features/timeline/timeline-screen";

export const metadata: Metadata = { title: "Timeline" };

export default async function TimelinePage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const { tab, add } = await searchParams;
  return <TimelineScreen classes={tab === "classes"} add={add === "1"} />;
}
