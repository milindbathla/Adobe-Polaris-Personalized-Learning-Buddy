"use client";

import katex from "katex";
import "katex/dist/katex.min.css";
import { Fragment, useMemo } from "react";
import { splitMath } from "./math-split";

/**
 * Text with LaTeX in it, as model-written questions use: $…$ and \(…\) inline, $$…$$ and \[…\] on their own line
 * (parsing rules in math-split.ts). Everything else stays plain text (React escapes it). KaTeX is bundled with the app
 * (no CDN, CLAUDE.md section 2) and runs with trust off. A formula KaTeX can't parse (an unsupported \ce{…}, say) is
 * shown as written, delimiters included, instead of failing the question.
 */
function render(math: string, display: boolean): string | null {
  try {
    return katex.renderToString(math, { displayMode: display, throwOnError: true, trust: false, strict: "ignore", output: "htmlAndMathml" });
  } catch {
    return null;
  }
}

export function MathText({ text, className }: { text: string; className?: string }) {
  const parts = useMemo(() => splitMath(text).map((p) => ("math" in p ? { ...p, html: render(p.math, p.display) } : p)), [text]);

  return (
    <span className={className}>
      {parts.map((p, i) => {
        if ("plain" in p) return <Fragment key={i}>{p.plain}</Fragment>;
        if (p.html === null) return <Fragment key={i}>{p.raw}</Fragment>;
        return <span key={i} className={p.display ? "my-1 block overflow-x-auto" : undefined} dangerouslySetInnerHTML={{ __html: p.html }} />;
      })}
    </span>
  );
}
