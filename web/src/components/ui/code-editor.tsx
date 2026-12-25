"use client";

import "highlight.js/styles/github-dark.min.css";
import { useMemo, useRef } from "react";
import { highlightCode } from "@/lib/highlight";

/**
 * A code box that colours as you type: a transparent textarea over a highlighted copy of the same text, with the
 * same font, padding and line height, scrolled together. Tab indents (four spaces); Shift+Tab leaves the box.
 */
export function CodeEditor({ id, value, onChange, language = "python", rows = 14, label }: {
  id: string; value: string; onChange: (v: string) => void; language?: string; rows?: number; label?: string;
}) {
  const pre = useRef<HTMLPreElement>(null);
  // a trailing newline needs a character after it, or the highlighted copy is one line shorter than the textarea
  const html = useMemo(() => highlightCode(value, language).html + "\n ", [value, language]);
  const box = "m-0 p-3 font-mono text-[13px] leading-[1.55] whitespace-pre";
  return (
    <div className="relative overflow-hidden rounded-xl border-[1.5px] border-line-strong bg-[#0d1117] focus-within:border-ink" style={{ height: `calc(${rows} * 1.55 * 13px + 24px)` }}>
      <pre ref={pre} aria-hidden style={{ tabSize: 4 }} className={`${box} pointer-events-none absolute inset-0 overflow-hidden`}>
        <code className="hljs !bg-transparent !p-0" dangerouslySetInnerHTML={{ __html: html }} />
      </pre>
      <textarea id={id} aria-label={label} spellCheck={false} autoCapitalize="off" autoCorrect="off" value={value}
        onChange={(e) => onChange(e.target.value.slice(0, 20000))}
        onScroll={(e) => { if (pre.current) { pre.current.scrollTop = e.currentTarget.scrollTop; pre.current.scrollLeft = e.currentTarget.scrollLeft; } }}
        onKeyDown={(e) => {
          if (e.key !== "Tab" || e.shiftKey) return;
          e.preventDefault();
          const el = e.currentTarget;
          const at = el.selectionStart;
          onChange(`${el.value.slice(0, at)}    ${el.value.slice(el.selectionEnd)}`);
          requestAnimationFrame(() => el.setSelectionRange(at + 4, at + 4));
        }}
        wrap="off" style={{ tabSize: 4 }}
        className={`${box} absolute inset-0 resize-none overflow-auto bg-transparent text-transparent caret-white outline-none selection:bg-white/25 selection:text-transparent`} />
    </div>
  );
}
