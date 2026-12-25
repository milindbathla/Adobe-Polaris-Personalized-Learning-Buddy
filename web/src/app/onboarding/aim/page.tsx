import type { Metadata } from "next";
import { Aim } from "@/features/onboarding/aim/aim";
import { getSession } from "@/server/backend/session";

export const metadata: Metadata = { title: "Your aim" };

export default async function AimPage() {
  return <Aim exploring={!!(await getSession())?.studentId} />;
}
