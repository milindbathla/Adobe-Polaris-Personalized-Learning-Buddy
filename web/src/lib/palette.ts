/**
 * One colour per course or category, as on the design's timeline. Pick by position in the backend's list,
 * so any set of courses gets colours. Skills and goals are teal.
 * Class names are written out in full so Tailwind finds them.
 */
export const TONES = {
  violet: { bg: "bg-violet", ink: "text-violet-ink", soft: "bg-violet-soft", hex: "#7479dd" },
  cyan: { bg: "bg-cyan", ink: "text-cyan-ink", soft: "bg-cyan-soft", hex: "#5cc8c2" },
  orange: { bg: "bg-orange", ink: "text-orange-ink", soft: "bg-orange-soft", hex: "#f2a35c" },
  pink: { bg: "bg-pink", ink: "text-pink-ink", soft: "bg-pink-soft", hex: "#e487ae" },
  purple: { bg: "bg-purple", ink: "text-purple-ink", soft: "bg-purple-soft", hex: "#ae84e6" },
  teal: { bg: "bg-teal", ink: "text-teal-ink", soft: "bg-teal-soft", hex: "#3fa89b" },
} as const;

export type Tone = keyof typeof TONES;

/**
 * Course colours: eight hues that differ in hue and lightness, checked with CIE delta-E (every pair >= 30 for normal
 * vision) and kept clear of the Goals teal. Courses take them in order of course code, so a course keeps its colour.
 * `ink` is the label colour on `soft` (contrast >= 4.5). Class names are written out in full so Tailwind finds them.
 * Ordered so the first five are the most distinct from each other.
 */
export const COURSE_PALETTE = [
  { bg: "bg-[#2f6bdc]", ink: "text-[#2b62ca]", soft: "bg-[#e4ecfa]", hex: "#2f6bdc" }, // blue
  { bg: "bg-[#e8961c]", ink: "text-[#946012]", soft: "bg-[#fcf1e1]", hex: "#e8961c" }, // orange
  { bg: "bg-[#c2307a]", ink: "text-[#ba2e75]", soft: "bg-[#f7e4ee]", hex: "#c2307a" }, // magenta
  { bg: "bg-[#4c8c2b]", ink: "text-[#407624]", soft: "bg-[#e8f0e3]", hex: "#4c8c2b" }, // green
  { bg: "bg-[#7a4a21]", ink: "text-[#7a4a21]", soft: "bg-[#eee7e2]", hex: "#7a4a21" }, // brown
  { bg: "bg-[#4fb6e8]", ink: "text-[#337494]", soft: "bg-[#e8f6fc]", hex: "#4fb6e8" }, // sky
  { bg: "bg-[#5b2d9e]", ink: "text-[#5b2d9e]", soft: "bg-[#eae4f2]", hex: "#5b2d9e" }, // purple
  { bg: "bg-[#6b7a90]", ink: "text-[#5e6b7f]", soft: "bg-[#eceef1]", hex: "#6b7a90" }, // slate
] as const;

/** Colour for the course at `index` in code order; the ninth course onward repeats from the start. */
export function courseColour(index: number) {
  return COURSE_PALETTE[((index % COURSE_PALETTE.length) + COURSE_PALETTE.length) % COURSE_PALETTE.length];
}

/** The same course gets the same colour on every screen: its place among this term's course codes, sorted.
 *  Codes outside that list (skills, other) are teal. */
export function courseColourOf(code: string | undefined, termCodes: (string | undefined)[]) {
  const sorted = [...new Set(termCodes)].filter((c) => c && c !== "SKILLS" && c !== "OTHER").sort();
  const i = sorted.indexOf(code);
  return i < 0 ? TONES.teal : courseColour(i);
}
