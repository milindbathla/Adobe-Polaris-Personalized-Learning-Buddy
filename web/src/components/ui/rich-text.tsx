"use client";

import "highlight.js/styles/github-dark.min.css";
import { Fragment, useMemo } from "react";
import { highlightCode } from "@/lib/highlight";
import { cn } from "@/lib/cn";
import { MathText } from "./math-text";

/**
 * Model-written text (questions, options, hints, explanations): fenced code blocks (```python, ```bash, …) as code
 * panels with their line breaks and indentation, `inline code` as code chips, LaTeX through MathText, blank lines as
 * paragraphs. Prose is plain React text; code is highlight.js output, which escapes the code text. Never HTML from the model.
 */
const FENCE = /```[ \t]*([A-Za-z0-9_+#.-]*)[ \t]*\n?([\s\S]*?)```/g;
const INLINE = /`([^`\n]+)`/g;

function Inline({ text }: { text: string }) {
  const parts: React.ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index! > last) parts.push(<MathText key={`t${last}`} text={text.slice(last, m.index)} />);
    parts.push(<code key={`c${m.index}`} className="rounded-md bg-fill px-1.5 py-0.5 font-mono text-[0.88em] text-ink">{m[1]}</code>);
    last = m.index! + m[0].length;
  }
  if (last < text.length) parts.push(<MathText key={`t${last}`} text={text.slice(last)} />);
  return <>{parts}</>;
}

export function RichText({ text, className, block = true }: { text: string; className?: string; block?: boolean }) {
  const segments = useMemo(() => {
    const out: { code?: string; lang?: string; prose?: string }[] = [];
    let last = 0;
    for (const m of text.matchAll(FENCE)) {
      if (m.index! > last) out.push({ prose: text.slice(last, m.index) });
      out.push({ lang: m[1] || "", code: m[2].replace(/\n$/, "") });
      last = m.index! + m[0].length;
    }
    if (last < text.length) out.push({ prose: text.slice(last) });
    return out;
  }, [text]);

  if (!block) return <span className={className}><Inline text={text} /></span>;
  return (
    <span className={cn("block", className)}>
      {segments.map((s, i) => {
        if (s.code !== undefined) {
          const hl = highlightCode(s.code, s.lang ?? "");
          return (
            <span key={i} className="my-2 block overflow-hidden rounded-xl bg-[#0d1117] text-left">
              {(s.lang || hl.language) && <span className="block border-b border-white/10 px-3 py-1 font-mono text-[12px] tracking-wide text-[#8b949e] uppercase">{s.lang || hl.language}</span>}
              {/* highlight.js output: the code text escaped, wrapped in its own token spans */}
              <pre className="overflow-x-auto p-3 font-mono text-[13px] leading-[1.55] whitespace-pre"><code className="hljs !bg-transparent !p-0" dangerouslySetInnerHTML={{ __html: hl.html }} /></pre>
            </span>
          );
        }
        // prose: blank lines are paragraphs, single line breaks are kept
        return s.prose!.split(/\n{2,}/).filter((p) => p.trim()).map((p, j) => (
          <Fragment key={`${i}-${j}`}>
            <span className="block whitespace-pre-line [&+&]:mt-2"><Inline text={p.trim()} /></span>
          </Fragment>
        ));
      })}
    </span>
  );
}
