/** An uploaded file's name without the trailing id and date digits: "Lecture26_ME301_08102026_41ff…" becomes "Lecture26 ME301". */
export const cleanTitle = (t: string) => {
  const c = t.replace(/[-_ ]?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi, "").replace(/[_ -]\d{6,8}(?=$|[_ -])/g, "")
    .replace(/\.pdf$/i, "").replace(/_+/g, " ").replace(/[\s-]+$/, "").trim();
  return c || t;
};

const GENERIC = /^(scan(ned)?([\s-]?(check|copy|\d+))*|untitled(\s*\d*)?|image(\s*\d*)?|img[\s_-]?\d+|document(\s*\d*)?|new note(\s*\d*)?|note(\s*\d*)?|page(\s*\d*)?|file(\s*\d*)?|screenshot.*|photo(\s*\d*)?|[\d\s-]+)$/i;

/** True when a title says nothing (scan, IMG_0012, untitled) or looks like garbage rather than words. */
export function isGenericTitle(raw: string): boolean {
  const t = cleanTitle(raw).trim();
  if (!t || GENERIC.test(t)) return true;
  const letters = (t.match(/\p{L}/gu) ?? []).length;
  return letters < t.replace(/\s/g, "").length * 0.6 || letters < 3;
}

const smallWords = new Set(["a", "an", "and", "of", "the", "in", "on", "for", "to", "vs", "or"]);
const titleCase = (s: string) =>
  s.split(/\s+/).map((w, i) => (/^[A-Z0-9]{2,}$/.test(w) || (i > 0 && smallWords.has(w.toLowerCase())) ? (smallWords.has(w.toLowerCase()) ? w.toLowerCase() : w)
    : w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())).join(" ");

/** First meaningful heading or line of extracted text: mostly letters and 3+ words, or a "# Title" / "Lecture 26: Topic" heading. */
function headingFrom(text: string): string | null {
  for (const line of text.split(/\r?\n/).slice(0, 40)) {
    const md = /^\s{0,3}#{1,3}\s+(.+)$/.exec(line);
    const s = (md ? md[1] : line).replace(/[*_`|]+/g, " ").replace(/\s+/g, " ").trim();
    if (s.length < 4) continue;
    const letters = (s.match(/\p{L}/gu) ?? []).length;
    if (letters < s.replace(/\s/g, "").length * 0.8) continue;
    const words = s.split(" ").filter((w) => /\p{L}{2,}/u.test(w));
    if (!md && !/^(lecture|chapter|unit|module|week|topic)\s+\d+/i.test(s) && words.length < 3) continue;
    if (words.length < 2 || words.some((w) => w.length > 25)) continue;
    return s.replace(/[.:;,\-\s]+$/, "");
  }
  return null;
}

/** A clean human title for a note; user-typed (non-generic) titles are returned cleaned but otherwise untouched. Null when nothing better is known. */
export function autoTitle(title: string, text: string): string | null {
  if (!isGenericTitle(title)) return null;
  const h = headingFrom(text);
  if (!h) return null;
  const t = titleCase(h);
  return t.length > 60 ? `${t.slice(0, 57).replace(/\s+\S*$/, "")}…` : t;
}
