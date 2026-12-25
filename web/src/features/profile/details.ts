import type { User } from "@/types/core";

/** What the Personal details tab edits. Name and email start from the signed-in user; the rest is placeholder. */
export interface Details { name: string; email: string; phone: string; gender: string; dob: string }

export const GENDERS = ["Female", "Male", "Non-binary", "Prefer not to say"] as const;

export function detailsOf(user: User, saved: Partial<Details>): Details {
  return { name: user.name, email: user.email, phone: "", gender: "Prefer not to say", dob: "", ...saved };
}

export function initialsOf(name: string) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");
}

export type DetailErrors = Partial<Record<"name" | "email" | "phone", string>>;

/** Messages are the board's. The phone number is optional; if given it needs 10 digits. */
export function validate(d: Details): DetailErrors {
  const errs: DetailErrors = {};
  if (!d.name.trim()) errs.name = "Enter your name.";
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(d.email)) errs.email = "Enter a valid email, like name@university.ac.in.";
  if (d.phone.trim() && (!/^\+?[\d\s()-]+$/.test(d.phone.trim()) || d.phone.replace(/\D/g, "").length < 10)) errs.phone = "Enter a 10-digit number, with country code if outside India.";
  return errs;
}

export function formatDate(iso: string) {
  const [y, m, d] = iso.split("-").map(Number);
  return y ? new Date(y, m - 1, d).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" }) : "";
}
