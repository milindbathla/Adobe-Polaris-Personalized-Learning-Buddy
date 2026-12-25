/**
 * Who the signed-in person is, as they entered it. The learning service stores no names or emails, so the screens take
 * them from the web's account store: the typed name, else the start of the sign-in email.
 */
import type { User } from "@/types/core";
import { findAccount } from "./store";

function initialsOf(name: string) {
  const words = name.split(/[\s._-]+/).filter(Boolean);
  const letters = words.length > 1 ? words[0][0] + words[words.length - 1][0] : name.slice(0, 2);
  return letters.toUpperCase();
}

export function withIdentity(user: User, email: string | undefined): User {
  if (!email) return user;
  const account = findAccount(email);
  const name = account?.name ?? email.split("@")[0];
  return {
    ...user,
    email,
    name,
    firstName: name.split(/\s+/)[0],
    initials: initialsOf(name),
    rollNumber: account?.rollNumber ?? user.rollNumber,
  };
}
