"use client";

import { ArrowDown, ArrowUp, Plus, X } from "lucide-react";
import { useId, useRef, useState } from "react";
import { sliderFill } from "@/components/ui/slider-fill";
import { Button, buttonClass } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Segmented } from "@/components/ui/segmented";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { useApi } from "@/hooks/use-api";
import { cn } from "@/lib/cn";
import { ChoiceGroup, EYEBROW, INPUT, LABEL, SelectField, Spinner, Switch, TabHeading, TextField, ToggleChip } from "./ui";
import { saveSection, type ProfileData } from "./saved";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;
const SLOTS = [["Early morning", "6–8 AM"], ["Morning", "8–12"], ["Afternoon", "12–5 PM"], ["Evening", "5–9 PM"], ["Late night", "9 PM+"]] as const;
const INTENSITY = ["Light", "Balanced", "Intensive"] as const;
const INTENSITY_HINT: Record<(typeof INTENSITY)[number], string> = {
  Light: "Fewer, shorter blocks. Good for busy exam weeks.",
  Balanced: "A steady pace around your classes. Recommended.",
  Intensive: "More practice and stretch goals. Best when you have time to spare.",
};
const MODES = ["Video lectures", "Reading materials", "Visual explanations", "Interactive learning", "Practice-based learning", "Concise revision notes"];
const FREQUENCY = ["After each topic", "Weekly", "Every two weeks", "Monthly", "Before exams"] as const;
const FORMATS = ["MCQ", "Numerical", "Short answer", "True or false", "Coding"];
const DIFFICULTY = ["Adaptive", "Easy", "Medium", "Hard"] as const;
const SOURCE_TYPES = ["Website", "YouTube channel", "Online course", "Reference book", "Uploaded material", "Resource link"];

interface Source { id: string; type: string; name: string; link: string }
interface Tag { n: string }
/** A skill measured from the student's graded answers (GET /api/me/skills). */
interface Assessed { name: string; percent: number; answers: number }
/** An assessed skill at or above this mastery estimate also counts as an academic strength. */
const STRENGTH_PERCENT = 70;
type GroupKey = "interest" | "skills" | "strengths" | "develop" | "curious";
const GROUPS: { key: GroupKey; name: string; hint: string; placeholder: string; badges?: boolean }[] = [
  { key: "interest", name: "Subjects of interest", hint: "Subjects you enjoy or want more of.", placeholder: "Add a subject" },
  { key: "skills", name: "Existing skills and abilities", hint: "What you can already do.", placeholder: "Add a skill", badges: true },
  { key: "strengths", name: "Areas of academic strength", hint: "Where you shine. Assessed ones come from your coursework.", placeholder: "Add a strength", badges: true },
  { key: "develop", name: "Skills you want to develop", hint: "Polaris will look for ways to build these.", placeholder: "Add a skill to develop" },
  { key: "curious", name: "Topics you’re curious about", hint: "Domains you’d like to explore someday.", placeholder: "Add a topic" },
];

interface Prefs {
  daily: number; weekly: number; days: string[]; slots: string[]; intensity: (typeof INTENSITY)[number];
  modes: string[]; freq: (typeof FREQUENCY)[number]; formats: string[]; difficulty: (typeof DIFFICULTY)[number];
  quizMinutes: string; timed: boolean; sources: Source[]; tags: Record<GroupKey, Tag[]>;
}

/** Neutral starting values: nothing is picked for the student. */
const START: Prefs = {
  daily: 60, weekly: 10, days: [], slots: [], intensity: "Balanced", modes: [], freq: "Weekly", formats: [], difficulty: "Adaptive",
  quizMinutes: "20", timed: false, sources: [],
  // Assessed skills come from the student's graded answers; these lists hold only what the student adds themselves.
  tags: { interest: [], skills: [], strengths: [], develop: [], curious: [] },
};

const toggled = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

/** Preferences: learning preferences, and interests and abilities, saved to the account. */
export function PreferencesTab() {
  const stored = useApi<ProfileData>("/api/me/profile");
  if (stored.error) return <ErrorState message={stored.error} onRetry={stored.retry} />;
  if (!stored.data) return <LoadingState label="Loading your preferences" />;
  return <PreferencesForm initial={{ ...START, ...(stored.data.prefs as Partial<Prefs>) }} />;
}

function PreferencesForm({ initial }: { initial: Prefs }) {
  const [prefs, setPrefs] = useState(initial);
  const [sub, setSub] = useState<"learning" | "interests">("learning");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  const change = (patch: Partial<Prefs>) => {
    setPrefs((p) => ({ ...p, ...patch }));
    setDirty(true);
  };
  async function save() {
    setSaving(true);
    const kept = await saveSection("prefs", prefs, "Preferences");
    setSaving(false);
    if (!kept) return;
    setDirty(false);
    setSaved(true);
  }
  const message = saving ? "Saving your preferences…" : dirty ? "You have unsaved changes."
    : saved ? "Preferences saved. Polaris knows them now. They don’t change your plan." : "Polaris keeps these in mind when it chats with you. They don’t change your plan.";

  return (
    <div className="grid grid-cols-1 gap-[18px]">
      <TabHeading title="Preferences" hint="Tell Polaris how you learn best. It keeps these in mind in chat; your plan hours and formats are set in onboarding and the goal flow.">
        <Segmented label="Preference categories" value={sub} onChange={setSub}
          options={[{ value: "learning", label: "Learning preferences" }, { value: "interests", label: "Interests and abilities" }]} />
      </TabHeading>

      {sub === "learning" ? (
        <div className="grid items-start gap-[18px] [grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr))]">
          <TimeCard prefs={prefs} change={change} />
          <ModesCard prefs={prefs} change={change} />
          <QuizCard prefs={prefs} change={change} />
          <SourcesCard prefs={prefs} change={change} />
        </div>
      ) : (
        <InterestsView prefs={prefs} change={change} />
      )}

      <div className="flex flex-wrap items-center justify-end gap-3.5">
        <p role="status" className="mr-auto max-w-[560px] text-[13px] text-sub">{message}</p>
        <Button variant="accent" size="lg"  onClick={() => void save()} disabled={!dirty || saving}>{saving && <Spinner />}{saving ? "Saving…" : dirty ? "Save preferences" : "Saved"}</Button>
      </div>
    </div>
  );
}

interface CardProps { prefs: Prefs; change: (patch: Partial<Prefs>) => void }

function CardHead({ id, title, hint, children }: { id: string; title: string; hint: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div>
        <h3 id={id} className="text-base font-extrabold text-ink">{title}</h3>
        <p className="text-[13px] text-muted">{hint}</p>
      </div>
      {children}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="grid gap-1.5"><span className={LABEL}>{label}</span>{children}</div>;
}

function Slider({ label, value, shown, hint, ...range }: { label: string; value: number; shown: string; hint?: string } & Omit<React.InputHTMLAttributes<HTMLInputElement>, "value" | "id" | "type">) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <label htmlFor={id} className={cn(LABEL, "flex justify-between")}><span>{label}</span><span className="font-semibold text-sub">{shown}</span></label>
      <input id={id} type="range" value={value} {...range} aria-describedby={hint ? `${id}-hint` : undefined} className="slider h-8 w-full text-ink" style={sliderFill(value, Number(range.min ?? 0), Number(range.max ?? 100))} />
      {hint && <span id={`${id}-hint`} className="text-xs text-muted">{hint}</span>}
    </div>
  );
}

function TimeCard({ prefs, change }: CardProps) {
  const hours = Math.floor(prefs.daily / 60), minutes = prefs.daily % 60;
  const planned = Math.round((prefs.daily * prefs.days.length) / 60 * 10) / 10;
  return (
    <Card aria-labelledby="tc-h" className="grid gap-4">
      <CardHead id="tc-h" title="Time commitment" hint="How much time you can give, and when." />
      <Slider label="Daily study time" shown={`${hours ? `${hours} h ` : ""}${minutes ? `${minutes} min` : ""} a day`} min={15} max={240} step={15} value={prefs.daily}
        onChange={(e) => change({ daily: Number(e.target.value) })} />
      <Slider label="Weekly commitment" shown={`${prefs.weekly} h a week`} min={2} max={30} step={1} value={prefs.weekly}
        hint={`About ${planned} h across your ${prefs.days.length} study days.`} onChange={(e) => change({ weekly: Number(e.target.value) })} />
      <Row label="Study days">
        <div role="group" aria-label="Study days" className="flex flex-wrap gap-2">
          {DAYS.map((d) => <ToggleChip key={d} on={prefs.days.includes(d)} onClick={() => change({ days: toggled(prefs.days, d) })}>{d}</ToggleChip>)}
        </div>
      </Row>
      <Row label="Preferred time slots">
        <div role="group" aria-label="Time slots" className="flex flex-wrap gap-2">
          {SLOTS.map(([k, t]) => (
            <ToggleChip key={k} on={prefs.slots.includes(k)} onClick={() => change({ slots: toggled(prefs.slots, k) })}>{k}<span className="text-[12px] font-semibold opacity-70">{t}</span></ToggleChip>
          ))}
        </div>
      </Row>
      <Row label="Plan intensity">
        <ChoiceGroup label="Plan intensity" options={INTENSITY} value={prefs.intensity} onChange={(v) => change({ intensity: v })} />
        <span className="text-xs text-muted">{INTENSITY_HINT[prefs.intensity]}</span>
      </Row>
    </Card>
  );
}

function ModesCard({ prefs, change }: CardProps) {
  const moves = useRef<Record<string, HTMLButtonElement | null>>({});
  function move(mode: string, by: -1 | 1) {
    const at = prefs.modes.indexOf(mode);
    const list = prefs.modes.slice();
    list.splice(at, 1);
    list.splice(at + by, 0, mode);
    change({ modes: list });
    // Keep focus on the item that moved (on its other button when this one has reached the end).
    const edge = by < 0 ? at + by === 0 : at + by === list.length - 1;
    requestAnimationFrame(() => moves.current[`${mode}-${edge ? (by < 0 ? "down" : "up") : by < 0 ? "up" : "down"}`]?.focus());
  }
  return (
    <Card aria-labelledby="mc-h" className="grid gap-4">
      <CardHead id="mc-h" title="Mode of content" hint="Pick any that work for you, then set your priority order." />
      <div role="group" aria-label="Content formats" className="flex flex-wrap gap-2">
        {MODES.map((m) => <ToggleChip key={m} on={prefs.modes.includes(m)} onClick={() => change({ modes: toggled(prefs.modes, m) })}>{m}</ToggleChip>)}
      </div>
      <div className="grid gap-2">
        <p className={EYEBROW}>Your priority order</p>
        {!prefs.modes.length && <p className="text-[13px] text-muted">No formats picked yet. Choose at least one above.</p>}
        <ol className="grid gap-1.5">
          {prefs.modes.map((m, i) => (
            <li key={m} className="flex items-center gap-2.5 rounded-xl bg-page px-3 py-1.5">
              <span aria-hidden className="grid size-6 place-items-center rounded-full bg-ink text-xs font-bold text-white">{i + 1}</span>
              <span className="mr-auto text-sm font-bold text-ink">{m}</span>
              <button type="button" ref={(el) => { moves.current[`${m}-up`] = el; }} aria-label={`Move ${m} up`} disabled={i === 0} onClick={() => move(m, -1)}
                className="grid size-8 place-items-center rounded-full text-sub hover:bg-hover disabled:opacity-30"><ArrowUp aria-hidden className="size-4" /></button>
              <button type="button" ref={(el) => { moves.current[`${m}-down`] = el; }} aria-label={`Move ${m} down`} disabled={i === prefs.modes.length - 1} onClick={() => move(m, 1)}
                className="grid size-8 place-items-center rounded-full text-sub hover:bg-hover disabled:opacity-30"><ArrowDown aria-hidden className="size-4" /></button>
            </li>
          ))}
        </ol>
      </div>
    </Card>
  );
}

function QuizCard({ prefs, change }: CardProps) {
  const timedLabel = useId();
  return (
    <Card aria-labelledby="qp-h" className="grid gap-4">
      <CardHead id="qp-h" title="Quiz preferences" hint="Polaris keeps your taste in mind in chat." />
      <Row label="Frequency"><ChoiceGroup label="Quiz frequency" options={FREQUENCY} value={prefs.freq} onChange={(v) => change({ freq: v })} /></Row>
      <Row label="Question formats">
        <div role="group" aria-label="Question formats" className="flex flex-wrap gap-2">
          {FORMATS.map((f) => <ToggleChip key={f} on={prefs.formats.includes(f)} onClick={() => change({ formats: toggled(prefs.formats, f) })}>{f}</ToggleChip>)}
        </div>
      </Row>
      <Row label="Difficulty"><ChoiceGroup label="Difficulty" options={DIFFICULTY} value={prefs.difficulty} onChange={(v) => change({ difficulty: v })} /></Row>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <SelectField label="Quiz length" value={prefs.quizMinutes} onChange={(v) => change({ quizMinutes: v })}
          options={["10", "20", "30", "45"].map((m) => ({ value: m, label: `${m} minutes` }))} className="min-w-[170px]" />
        <div className="flex items-center gap-3">
          <span id={timedLabel} className="grid text-sm font-bold text-ink">Timed quizzes
            <span className="text-xs font-medium text-muted">{prefs.timed ? "A countdown shows during quizzes." : "Take as long as you need."}</span>
          </span>
          <Switch on={prefs.timed} onChange={(timed) => change({ timed })} labelledBy={timedLabel} />
        </div>
      </div>
    </Card>
  );
}

function SourcesCard({ prefs, change }: CardProps) {
  const [form, setForm] = useState<Source | null>(null);
  const [tried, setTried] = useState(false);
  const addButton = useRef<HTMLButtonElement>(null);
  const bad = tried && !!form && !form.name.trim();
  const patch = (p: Partial<Source>) => setForm((f) => (f ? { ...f, ...p } : f));
  const isBook = form?.type === "Reference book";

  function close() {
    setForm(null);
    setTried(false);
    requestAnimationFrame(() => addButton.current?.focus());
  }
  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!form) return;
    if (!form.name.trim()) {
      setTried(true);
      (e.currentTarget.elements.namedItem("name") as HTMLElement | null)?.focus();
      return;
    }
    const clean = { ...form, name: form.name.trim(), link: form.link.trim() };
    change({ sources: prefs.sources.some((s) => s.id === form.id) ? prefs.sources.map((s) => (s.id === form.id ? clean : s)) : [...prefs.sources, clean] });
    close();
  }

  return (
    <Card aria-labelledby="ss-h" className="grid gap-3.5">
      <CardHead id="ss-h" title="Study resource sources" hint="Places Polaris should pull study material from.">
        {!form && (
          <button ref={addButton} type="button" className={buttonClass({ variant: "secondary", size: "sm" })} onClick={() => { setForm({ id: `s${Date.now()}`, type: "Website", name: "", link: "" }); setTried(false); }}>
            <Plus aria-hidden className="size-3.5" />Add source
          </button>
        )}
      </CardHead>
      {form && (
        <form onSubmit={submit} noValidate aria-label={prefs.sources.some((s) => s.id === form.id) ? "Edit source" : "Add a source"} className="grid gap-2.5 rounded-2xl bg-fill p-3.5">
          <p className="text-sm font-bold text-ink">{prefs.sources.some((s) => s.id === form.id) ? "Edit source" : "Add a source"}</p>
          <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(150px,1fr))]">
            <SelectField label="Type" value={form.type} onChange={(type) => patch({ type })} options={SOURCE_TYPES} />
            <TextField name="name" label="Name" value={form.name} onChange={(e) => patch({ name: e.target.value })} placeholder="e.g. MIT OpenCourseWare" error={bad ? "Give this source a name." : undefined} />
            <TextField label={isBook ? "Author or edition" : "Link or file"} value={form.link} onChange={(e) => patch({ link: e.target.value })} placeholder={isBook ? "e.g. Gilbert Strang, 5th edition" : "e.g. ocw.mit.edu"} />
          </div>
          {form.type === "Uploaded material" && (
            <label className="inline-flex h-8 w-fit cursor-pointer items-center rounded-full border-2 border-line-strong bg-surface px-3.5 text-[13px] font-bold text-text focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent hover:bg-fill">
              Choose file
              <input type="file" className="sr-only" onChange={(e) => { const f = e.target.files?.[0]; if (f) patch({ link: f.name, name: form.name || f.name.replace(/\.[^.]+$/, "") }); }} />
            </label>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={close}>Cancel</Button>
            <Button variant="accent" type="submit" >{prefs.sources.some((s) => s.id === form.id) ? "Save source" : "Add source"}</Button>
          </div>
        </form>
      )}
      {!prefs.sources.length && <p className="text-[13px] text-muted">No sources yet. Add a website, channel, course or book you trust.</p>}
      <ul>
        {prefs.sources.map((s) => (
          <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-fill py-2.5 first:border-t-0">
            <div className="grid min-w-0 gap-0.5">
              <span className="flex flex-wrap items-center gap-2"><span className="inline-flex h-[22px] items-center rounded-full bg-fill px-2.5 text-xs font-bold text-sub">{s.type}</span><strong className="text-sm text-ink">{s.name}</strong></span>
              <span className="truncate text-xs text-muted">{s.link || "—"}</span>
            </div>
            <div className="flex gap-1">
              <Button size="sm" variant="ghost" aria-label={`Edit ${s.name}`} onClick={() => { setForm(s); setTried(false); }}>Edit</Button>
              <Button size="sm" variant="ghost" aria-label={`Remove ${s.name}`} onClick={() => change({ sources: prefs.sources.filter((x) => x.id !== s.id) })}>Remove</Button>
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function InterestsView({ prefs, change }: CardProps) {
  const measured = useApi<{ assessed: Assessed[] }>("/api/me/skills");
  const assessed = measured.data?.assessed ?? [];
  const measuredFor = (key: GroupKey) =>
    key === "skills" ? assessed : key === "strengths" ? assessed.filter((a) => a.percent >= STRENGTH_PERCENT) : [];
  return (
    <div className="grid gap-3.5">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px] text-sub">
        <span className={EYEBROW}>Key</span>
        <span className="flex items-center gap-2"><span className="inline-flex h-[22px] items-center rounded-full bg-ink px-2 text-[12px] font-bold text-white">Assessed</span>Measured by your quizzes and coursework</span>
        <span className="flex items-center gap-2"><span className="inline-flex h-[22px] items-center rounded-full border border-faint px-2 text-[12px] font-bold text-sub">Self-reported</span>Added by you</span>
      </div>
      <div className="grid items-start gap-[18px] [grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr))]">
        {GROUPS.map((g) => <TagGroup key={g.key} group={g} tags={prefs.tags[g.key]} assessed={measuredFor(g.key)} onChange={(tags) => change({ tags: { ...prefs.tags, [g.key]: tags } })} />)}
      </div>
    </div>
  );
}

function TagGroup({ group, tags, assessed, onChange }: { group: (typeof GROUPS)[number]; tags: Tag[]; assessed: Assessed[]; onChange: (tags: Tag[]) => void }) {
  const [draft, setDraft] = useState("");
  const id = useId();
  function add(e: React.FormEvent) {
    e.preventDefault();
    const n = draft.trim();
    if (!n) return;
    onChange([...tags, { n }]);
    setDraft("");
  }
  return (
    <Card aria-labelledby={id} className="grid gap-3">
      <CardHead id={id} title={group.name} hint={group.hint} />
      <ul aria-label={group.name} className="flex flex-wrap gap-2">
        {/* measured, so not removable here: more practice changes them */}
        {assessed.map((a) => (
          <li key={`a-${a.name}`} title={`From ${a.answers} graded answer${a.answers === 1 ? "" : "s"}`}
            className="inline-flex min-h-8 items-center gap-2 rounded-full bg-fill py-1 pr-3 pl-3 text-[13px] font-bold text-ink">
            {a.name}
            <span className="inline-flex h-[22px] items-center rounded-full bg-ink px-2 text-[12px] font-bold text-white">Assessed · {a.percent}%</span>
          </li>
        ))}
        {group.badges && !assessed.length && !tags.length && <li className="text-[13px] text-muted">Nothing assessed yet. Take a quiz and measured skills show here.</li>}
        {tags.map((t, i) => (
          <li key={`${t.n}${i}`} className="inline-flex min-h-8 items-center gap-2 rounded-full bg-fill py-1 pr-1 pl-3 text-[13px] font-bold text-ink">
            {t.n}
            {group.badges && <span className="inline-flex h-[22px] items-center rounded-full border border-faint px-2 text-[12px] font-bold text-sub">Self-reported</span>}
            <button type="button" aria-label={`Remove ${t.n}`} data-no-motion onClick={() => onChange(tags.filter((_, j) => j !== i))} className="grid size-6 place-items-center rounded-full text-sub hover:bg-hover hover:text-ink"><X aria-hidden className="size-3.5" /></button>
          </li>
        ))}
      </ul>
      <form onSubmit={add} className="flex gap-2">
        <label className="min-w-0 flex-1"><span className="sr-only">Add to {group.name}</span>
          <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={group.placeholder} className={INPUT} /></label>
        <Button type="submit" variant="secondary">Add</Button>
      </form>
    </Card>
  );
}
