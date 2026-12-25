export const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;
/** University addresses: .edu, .edu.xx or .ac.xx */
export const UNIVERSITY_RE = /\.(ac\.[a-z]{2}|edu(\.[a-z]{2})?)$/i;

/** Letters, digits and . _ % + - before the @; dot-separated labels after it; a letters-only ending of 2 to 24. */
const STRICT_RE = /^[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}$/;

/** Common misspellings of the big mail domains: refused with the fix named (no network lookup: nothing leaves the machine). */
const TYPOS: Record<string, string> = {
  "gmial.com": "gmail.com", "gmai.com": "gmail.com", "gmail.co": "gmail.com", "gmail.con": "gmail.com", "gamil.com": "gmail.com", "gnail.com": "gmail.com",
  "gmail.in": "gmail.com", "yaho.com": "yahoo.com", "yahooo.com": "yahoo.com", "yahoo.con": "yahoo.com", "hotmial.com": "hotmail.com",
  "hotmail.con": "hotmail.com", "outlok.com": "outlook.com", "outlook.con": "outlook.com", "iclod.com": "icloud.com", "icloud.con": "icloud.com",
};

/** Why an address can't be used, or "" when it can. Checked before a code is sent. */
export function emailProblem(email: string) {
  const v = email.trim();
  if (!v) return "Enter your email address.";
  if (!EMAIL_RE.test(v) || !STRICT_RE.test(v) || v.includes("..") || /^\.|\.@|@.*\.\./.test(v)) return "That email isn’t valid. Check it for typos, like name@university.edu.";
  const domain = v.split("@")[1].toLowerCase();
  if (TYPOS[domain]) return `Did you mean ${v.split("@")[0]}@${TYPOS[domain]}?`;
  return "";
}

export const emailError = emailProblem;
