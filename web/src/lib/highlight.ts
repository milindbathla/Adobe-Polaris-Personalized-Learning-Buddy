import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import c from "highlight.js/lib/languages/c";
import cpp from "highlight.js/lib/languages/cpp";
import java from "highlight.js/lib/languages/java";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import matlab from "highlight.js/lib/languages/matlab";
import python from "highlight.js/lib/languages/python";
import r from "highlight.js/lib/languages/r";
import shell from "highlight.js/lib/languages/shell";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";

/** Syntax highlighting for quiz code (bundled highlight.js, only the languages quizzes use; no CDN). */
const LANGS = { bash, c, cpp, java, javascript, json, matlab, python, r, shell, sql, typescript };
for (const [name, lang] of Object.entries(LANGS)) if (!hljs.getLanguage(name)) hljs.registerLanguage(name, lang);
const ALIAS: Record<string, string> = { py: "python", python3: "python", sh: "bash", zsh: "bash", console: "shell",
  js: "javascript", ts: "typescript", "c++": "cpp", m: "matlab", octave: "matlab" };

/** Escaped, highlighted HTML for `code` (highlight.js escapes the text). Unknown or no language: auto-detected among
 *  the registered ones, or plain escaped text when nothing fits. */
export function highlightCode(code: string, lang = ""): { html: string; language: string } {
  const name = ALIAS[lang.toLowerCase()] ?? lang.toLowerCase();
  if (name && hljs.getLanguage(name)) return { html: hljs.highlight(code, { language: name, ignoreIllegals: true }).value, language: name };
  const auto = hljs.highlightAuto(code, Object.keys(LANGS));
  return { html: auto.value, language: auto.language ?? "" };
}
