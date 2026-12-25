/** Syllabus lines as extracted from the PDFs: drop week markers and repeats, keep the wording. The Plan screen counts
 *  ticked topics against these same names. */
export function cleanTopics(topics: string[]): string[] {
  const seen = new Set<string>();
  return topics
    .map((t) => t.replace(/^\[Weeks?[^\]]*\]\s*/i, "").replace(/\s+/g, " ").trim())
    .filter((t) => t.length > 1 && t.length <= 160 && !/^(reading list|course context)\b:?$/i.test(t) && !seen.has(t.toLowerCase()) && seen.add(t.toLowerCase()));
}
