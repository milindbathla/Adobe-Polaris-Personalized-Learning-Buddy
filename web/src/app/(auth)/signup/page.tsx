import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { getSession } from "@/server/backend/session";
import { SignupFlow } from "@/features/auth/signup-flow";

export const metadata: Metadata = { title: "Sign up" };

export default async function SignupPage() {
  // Verified here, not in the proxy: a forged or revoked cookie must reach the form, not loop.
  if ((await getSession())?.studentId) redirect("/dashboard");
  return <SignupFlow />;
}
