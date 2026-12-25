/** One piece of a text with LaTeX in it: plain text, or a formula with the text it was written as (for the fallback). */
export type MathPart = { plain: string } | { math: string; display: boolean; raw: string };

const MAX_FORMULA = 400;

/** Index of the first `close` at or after `from` that is not escaped with a backslash, or -1. */
function findClose(text: string, close: string, from: number): number {
  for (let i = from; i < text.length; i++) {
    if (text[i] === "\\" && close !== "$" && text.startsWith(close, i)) return i; // \) and \] start with a backslash
    if (text[i] === "\\") { if (close === "$") i++; continue; }
    if (close === "$$" || close === "$") { if (text.startsWith(close, i)) return i; }
  }
  return -1;
}

/**
 * Split text into plain and maths pieces: $…$ and \(…\) inline, $$…$$ and \[…\] display.
 * A lone currency "$" is not maths: an inline $…$ needs no space inside its edges, no newline, and its closing "$" must
 * not be followed by a digit, so "costs $5 and $6" and "$5-$6" stay text while "$0.2$" and "$5$" are formulas.
 * An unmatched "$" stays plain, and "\$" is a literal dollar sign.
 */
export function splitMath(text: string): MathPart[] {
  const out: MathPart[] = [];
  let plain = "";
  const flush = () => { if (plain) { out.push({ plain }); plain = ""; } };
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    if (c === "\\" && text[i + 1] === "$") { plain += "$"; i += 2; continue; }
    let end = -1, display = false, body = "";
    if (c === "$" && text[i + 1] === "$") {
      const j = findClose(text, "$$", i + 2);
      if (j > i + 2) { end = j + 2; display = true; body = text.slice(i + 2, j); }
    } else if (c === "$") {
      const j = findClose(text, "$", i + 1);
      if (j > i + 1) {
        const b = text.slice(i + 1, j);
        if (!/^\s|\s$|\n/.test(b) && !/\d/.test(text[j + 1] ?? "")) { end = j + 1; body = b; }
      }
    } else if (c === "\\" && (text[i + 1] === "(" || text[i + 1] === "[")) {
      const close = text[i + 1] === "(" ? "\\)" : "\\]";
      const j = text.indexOf(close, i + 2);
      if (j > i + 2) { end = j + 2; display = text[i + 1] === "["; body = text.slice(i + 2, j); }
    }
    if (end > 0 && body.trim() && body.length <= MAX_FORMULA) {
      flush();
      out.push({ math: body.trim(), display, raw: text.slice(i, end) });
      i = end;
    } else {
      plain += c;
      i += 1;
    }
  }
  flush();
  return out;
}
