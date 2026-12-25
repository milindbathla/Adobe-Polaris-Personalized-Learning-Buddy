import type { Metadata } from "next";
import { Academics } from "@/features/onboarding/academics/academics";

export const metadata: Metadata = { title: "Academic details" };

export default function AcademicsPage() {
  return <Academics />;
}
