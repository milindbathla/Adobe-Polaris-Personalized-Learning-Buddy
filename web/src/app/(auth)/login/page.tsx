import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { getSession } from "@/server/backend/session";
import { LoginForm } from "@/features/auth/login-form";

export const metadata: Metadata = { title: "Log in" };

export default async function LoginPage() {
  // Verified here, not in the proxy: a forged or revoked cookie must reach the form, not loop.
  if ((await getSession())?.studentId) redirect("/dashboard");
  return <LoginForm />;
}
