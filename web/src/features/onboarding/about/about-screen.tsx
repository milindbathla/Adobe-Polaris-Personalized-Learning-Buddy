"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { RichText } from "@/components/ui/rich-text";
import { ROUTES } from "@/lib/constants";
import { FolderShell, shellClass } from "./folder-shell";
import { lcSet, useStored } from "./store";
import { useOnboarding, type Reply } from "./use-onboarding";
import "./about.css";

const cx = (names: string) => names.split(" ").map((name) => `oba-${name}`).join(" ");

const orb = (size: number) => <Image className={cx("lc-orb")} src="/images/polaris-ai.png" alt="" aria-hidden="true" width={size} height={size} />;

const OTHER = "__other__";
const EXTRAS = [
  ["allow_none", "__none__", "None of these"],
  ["allow_not_sure", "__not_sure__", "Not sure"],
  ["allow_skip", "__skip__", "Skip"],
] as const;

/**
 * Answer chips from the question bank carry LaTeX without $ delimiters ("y(x) = C_1 e^{2x}"); shown as typed they
 * read as code. A label with a TeX command, a braced super/subscript or a subscripted letter is rendered as maths.
 */
const BARE_TEX = /\\[a-zA-Z]+|[\^_]\{|[A-Za-z]_\d/;
const chipText = (label: string) => (!label.includes("$") && BARE_TEX.test(label) ? `$${label}$` : label);

/** The one number in "my CPI is 8.5" or "8,5 / 10"; anything unclear goes as typed, for the backend to refuse. */
function numberIn(text: string) {
  const found = text.replace(/(\/|out of)\s*10\b/i, "").replace(/(\d),(\d)/g, "$1.$2").match(/\d+(\.\d+)?/g);
  return found?.length === 1 ? found[0] : text;
}

type Line = { me?: boolean; t: string };
type Chat = { session: string; lines: Line[] };
/** One chat, driven by the backend: it asks, the student answers with a chip or in their own words. */
export function AboutScreen({ exploring }: { exploring?: boolean }) {
  const { view, busy, error, answer, load } = useOnboarding();
  const stored = useStored<Chat>("chat");
  const lines = view && stored?.session === view.session_id ? stored.lines : [];
  const q = view?.question ?? null;
  const review = q?.id === "review";
  const [draft, setDraft] = useState("");
  const [picked, setPicked] = useState<{ id: string; values: string[] }>({ id: "", values: [] });
  const [fixing, setFixing] = useState("");
  const [hint, setHint] = useState("");
  const logRef = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  });

  // Once the preferences are in, the backend offers its goal suggestions: show them on the goal map, unless the
  // student came back to the chat on purpose (?chat).
  const qid = q?.id;
  useEffect(() => {
    if (qid === "goal_choice" && !new URLSearchParams(window.location.search).has("chat")) window.location.assign(ROUTES.onboard.goalMap);
  }, [qid]);

  const values = q && picked.id === q.id ? picked.values : (q?.options.filter((o) => o.preselected).map((o) => o.value) ?? []);
  const multi = q?.kind === "multi";
  const free = q?.kind === "text" || q?.kind === "number";
  const correcting = !!q && fixing === q.id;
  const labelOf = (v: string) => q?.options.find((o) => o.value === v)?.label ?? EXTRAS.find((e) => e[1] === v)?.[2] ?? v;

  async function send(reply: Omit<Reply, "question_id">, said: string) {
    if (!q || !view || busy) return;
    const session = view.session_id;
    const asked = [{ t: q.prompt }];
    if (await answer({ question_id: q.id, ...reply })) {
      lcSet("chat", { session, lines: [...lines, ...asked, { me: true, t: said }] });
      // The goal map says which preferences its suggestions are based on.
      if (q.id === "interests" || q.id === "activities") {
        lcSet(`pref:${q.id}`, said);
        // one entry per pick: labels such as "Maths, puzzles and logic" contain commas themselves
        lcSet(`pref:${q.id}:list`, [...(reply.selected ?? []).filter((v) => !v.startsWith("__")).map(labelOf), ...(reply.other_text ? [reply.other_text] : [])]);
      }
      setDraft("");
      setFixing("");
      setHint("");
    }
  }

  function choose(value: string) {
    if (!q) return;
    // "Some rows are wrong" needs the correction typed before it can be sent.
    if (value === "fix") {
      setFixing(q.id);
      input.current?.focus();
      return;
    }
    if (!multi) return void send({ selected: [value] }, labelOf(value));
    const next = values.includes(value) ? values.filter((v) => v !== value) : [...values, value];
    if (q.max_select && next.length > q.max_select) return;
    setPicked({ id: q.id, values: next });
  }

  const extras = q ? EXTRAS.filter(([flag]) => q[flag]) : [];

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const text = draft.trim();
    if (!q || !text) return;
    if (review) return setHint("Your answers are in. Press Continue to see your goal.");
    if (correcting) return void send({ selected: ["fix"], other_text: text }, text);
    // Typing the wording of a suggested reply is the same as pressing it.
    const same = (label: string) => label.toLowerCase() === text.toLowerCase();
    const option = q.options.find((o) => same(o.label));
    if (option) {
      // These two don't send, so nothing else would clear the box.
      if (multi || option.value === "fix") setDraft("");
      return choose(option.value);
    }
    const extra = extras.find(([, , label]) => same(label));
    if (extra) return void send({ selected: [extra[1]] }, extra[2]);
    if (free) return void send({ selected: [], value: q.kind === "number" ? numberIn(text) : text }, text);
    if (q.allow_other) return void send({ selected: [...(multi ? values : []), OTHER], other_text: text }, text);
    setHint(q.options.length || extras.length ? "Pick one of the suggested replies, or type it exactly." : "This step can’t be typed yet.");
  }

  return (
    <FolderShell exploring={exploring} step={4} offset={80} cardStyle={{ padding: "34px 52px 26px" }}>
      <div className={cx("gk")}>
        <div className={cx("gk-chat")}>
          <div ref={logRef} className={cx("gk-log")} role="log" aria-label="Conversation with Polaris">
            <div>
              <div className={cx("gk-head")}>
                {orb(28)}
                <span className={cx("gk-who")}>Polaris</span>
              </div>
              <h1 id="q" className={cx("gk-hero")}>A few questions, then your plan.</h1>
            </div>
            {lines.map((m, i) =>
              m.me ? (
                <p key={i} className={cx("gk-me")}>{m.t}</p>
              ) : (
                <div key={i} className={cx("gk-b")}>
                  {orb(22)}
                  <div><div className={cx("gk-bt")}><RichText text={m.t} /></div></div>
                </div>
              ),
            )}
            {q && !review && (
              <div className={cx("gk-b")}>
                {orb(22)}
                <div>
                  {/* bank questions carry LaTeX and fenced code: render them, never show the raw markup */}
                  <div className={cx("gk-bt")}><RichText text={q.prompt} /></div>
                  {view?.notice && <p className={cx("gk-bt")}>{view.notice}</p>}
                </div>
              </div>
            )}
            {review && (
              <div className={cx("gk-b")}>
                {orb(22)}
                <div>
                  {view?.notice && <p className={cx("gk-bt")}>{view.notice}</p>}
                  <p className={cx("gk-bt")}>That’s everything. Have a look at your goal next.</p>
                </div>
              </div>
            )}
            {busy && (
              <div className={cx("gk-b")} role="status">
                {orb(22)}
                <span className={cx("gk-dots")}><i /><i /><i /><span className={shellClass("sr")}>Polaris is typing</span></span>
              </div>
            )}
          </div>
          <div className={cx("gk-comp")}>
            {error && (
              <p role="alert" className={cx("gk-bt")}>
                {error} {!view && <button type="button" className={cx("gk-skip")} onClick={() => void load()} data-no-motion>Try again</button>}
              </p>
            )}
            {hint && <p role="status" className={cx("gk-bt")}>{hint}</p>}
            {/* above the options and outside their scroll box, so a long list never hides it */}
            {q && !review && multi && (
              <div className={cx("gk-pick")}>
                <button type="button" className={`${cx("gk-done")} ${shellClass("lc-primary")}`} disabled={busy || !values.length}
                  onClick={() => void send({ selected: values }, values.map(labelOf).join(", "))} data-no-motion>
                  Done{values.length ? ` (${values.length})` : ""}
                </button>
              </div>
            )}
            {q && !review && (q.options.length > 0 || extras.length > 0) && (
              <div className={cx("gk-chips")} role="group" aria-label="Suggested replies" style={{ maxHeight: 190, overflowY: "auto" }}>
                {q.options.map((o) => (
                  <button key={o.value} type="button" className={cx(multi ? "gk-pill" : "gk-chip")} disabled={busy}
                    aria-pressed={multi ? values.includes(o.value) : undefined} onClick={() => choose(o.value)} data-no-motion>
                    <RichText text={chipText(o.label)} block={false} />
                  </button>
                ))}
                {extras.map(([, value, label]) => (
                  <button key={value} type="button" className={cx("gk-chip")} disabled={busy} onClick={() => void send({ selected: [value] }, label)} data-no-motion>
                    {label}
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      <footer className={cx("gk-foot")}>
        {q && (
          <form className={cx("gk-in gk-fin")} onSubmit={submit}>
            <input ref={input} type="text" name="answer" autoComplete="off" aria-label="Your answer"
              placeholder={correcting ? "Type the rows as CODE GRADE TERM" : q.kind === "number" ? "Type a number" : free ? "Type your answer" : "Or type your reply"}
              value={draft} onChange={(e) => { setDraft(e.target.value); setHint(""); }} />
            <button type="submit" className={`${cx("gk-send")} ${shellClass("lc-primary")}`} aria-label="Send" disabled={busy || !draft.trim()} data-no-motion>
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
            </button>
          </form>
        )}
        <div className={cx("gk-act")}>
          {review ? (
            <Link className={shellClass("lc-primary ob-cta")} href={ROUTES.onboard.goal} data-no-motion>Continue <span aria-hidden="true">→</span></Link>
          ) : (
            <button type="button" className={shellClass("lc-primary ob-cta")} disabled title="Answer Polaris’s questions first">Continue <span aria-hidden="true">→</span></button>
          )}
        </div>
      </footer>
    </FolderShell>
  );
}
