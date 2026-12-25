import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { TeachbackTake } from "@/features/voice-practice/teachback-session";

export const metadata: Metadata = { title: "Teach-back" };

export default async function TeachbackPage({ params }: { params: Promise<{ quizId: string }> }) {
  const { quizId } = await params;
  if (!/^t-[A-Z0-9]{2,16}$/.test(quizId)) notFound();
  return <TeachbackTake quizId={quizId} />;
}
