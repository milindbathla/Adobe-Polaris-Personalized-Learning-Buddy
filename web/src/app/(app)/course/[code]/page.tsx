import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { cache } from "react";
import { CourseView } from "@/features/course/course-view";
import { BackendError } from "@/server/backend/client";
import { course } from "@/server/backend/projections/course";
import { getSession } from "@/server/backend/session";

type Props = { params: Promise<{ code: string }> };

// cached per request: the title and the page ask for the same course
const load = cache(async (code: string) => {
  const studentId = (await getSession())?.studentId;
  if (!studentId) redirect(`/login?next=/course/${encodeURIComponent(code)}`);
  try {
    return await course(studentId, code.toUpperCase());
  } catch (e) {
    if (e instanceof BackendError && e.status === 404) return null;
    throw e;
  }
});

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  return { title: (await load((await params).code.toUpperCase()))?.name ?? "Course" };
}

export default async function CoursePage({ params }: Props) {
  const { code } = await params;
  if (code !== code.toUpperCase()) redirect(`/course/${encodeURIComponent(code.toUpperCase())}`);
  const detail = await load(code);
  if (!detail) notFound();
  return <CourseView key={detail.code} code={detail.code} />;
}
