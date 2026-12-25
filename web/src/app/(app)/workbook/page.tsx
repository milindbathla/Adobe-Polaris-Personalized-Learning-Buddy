import type { Metadata } from "next";
import { Suspense } from "react";
import { PageSkeleton } from "@/components/ui/skeleton";
import { Workbook } from "@/features/workbook/workbook";

const TABS: Record<string, string> = { notes: "Notes", flashcards: "Flash cards", assignments: "Assignments", quizzes: "Quizzes", practice: "Practice set", exams: "Exam prep", drill: "Quizzes" };

/** A title per tab ("Quizzes · Workbook"), so tabs, history and bookmarks are told apart. */
export async function generateMetadata({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }): Promise<Metadata> {
  const tab = (await searchParams).tab;
  return { title: `${TABS[typeof tab === "string" ? tab : ""] ?? "Notes"} · Workbook` };
}

export default function WorkbookPage() {
  return (
    <Suspense fallback={<PageSkeleton tabs={3} body="split" />}>
      <Workbook />
    </Suspense>
  );
}
