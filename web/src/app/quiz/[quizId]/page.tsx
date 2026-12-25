import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { QuizTake } from "@/features/quiz/quiz-take";
import { ROUTES } from "@/lib/constants";

export const metadata: Metadata = { title: "Quiz" };

/** A link to a quiz that was already taken (a `sess-` id) opens its result. Only the Retake button, which adds
 *  ?retake=1, starts a new timed attempt. */
export default async function QuizPage({ params, searchParams }: {
  params: Promise<{ quizId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { quizId } = await params;
  const { retake } = await searchParams;
  if (quizId.startsWith("sess-") && retake !== "1") redirect(`${ROUTES.workbook}?tab=quizzes&open=${encodeURIComponent(quizId)}`);
  return <QuizTake quizId={quizId} />;
}
