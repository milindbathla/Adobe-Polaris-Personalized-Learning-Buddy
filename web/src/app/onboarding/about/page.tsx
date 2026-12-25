import type { Metadata } from "next";
import { AboutScreen } from "@/features/onboarding/about/about-screen";
import { getSession } from "@/server/backend/session";

export const metadata: Metadata = { title: "Getting to know you" };

export default async function AboutPage() {
  return <AboutScreen exploring={!!(await getSession())?.studentId} />;
}
