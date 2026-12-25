"use client";

import { useRef } from "react";
import { cn } from "@/lib/cn";
import { Switch } from "@/features/profile/ui";
import { SettingRow, SettingsGroup } from "./group";
import { useStoredChoice } from "./use-stored-choice";

const THEMES = ["Light", "Dark", "System"] as const;
const SIZES = ["Small", "Default", "Large"] as const;

/** One choice from a few, as radio buttons in a pill. Arrow keys move the choice; only the chosen one is in the Tab order. */
function RadioPills<T extends string>({ label, options, value, onChange }: { label: string; options: ReadonlyArray<T>; value: T; onChange: (v: T) => void }) {
  const box = useRef<HTMLDivElement>(null);
  function onKeyDown(e: React.KeyboardEvent) {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const at = (options.indexOf(value) + step + options.length) % options.length;
    onChange(options[at]);
    box.current?.querySelectorAll<HTMLElement>('[role="radio"]')[at]?.focus();
  }
  return (
    <div ref={box} role="radiogroup" aria-label={label} onKeyDown={onKeyDown} className="flex rounded-full bg-fill p-[3px]">
      {options.map((o) => (
        <button key={o} type="button" role="radio" aria-checked={o === value} tabIndex={o === value ? 0 : -1} data-no-motion onClick={() => onChange(o)}
          className={cn("h-[30px] rounded-full px-3.5 text-[13.5px] font-bold", o === value ? "bg-surface text-ink shadow-sm" : "text-sub hover:text-ink")}>
          {o}
        </button>
      ))}
    </div>
  );
}

/** A switch kept in this browser only. */
export function StoredSwitch({ name, title, hint, fallback }: { name: string; title: string; hint?: string; fallback: boolean }) {
  const [value, set] = useStoredChoice(name, fallback ? "on" : "off");
  return (
    <SettingRow title={title} hint={hint}>
      <Switch on={value === "on"} onChange={(on) => set(on ? "on" : "off")} label={title} />
    </SettingRow>
  );
}

/** Appearance and accessibility. The choices are remembered in this browser. Theme and text size restyle the app
 *  (components/appearance.tsx); speech to text is stored only. */
export function ExperienceSection() {
  const [theme, setTheme] = useStoredChoice("theme", "Light");
  const [size, setSize] = useStoredChoice("text-size", "Default");
  const one = <T extends string>(options: ReadonlyArray<T>, v: string) => (options.includes(v as T) ? (v as T) : options[0]);
  return (
    <div className="grid gap-[22px]">
      <SettingsGroup title="Appearance">
        <SettingRow title="Light/dark/system theme"><RadioPills label="Light/dark/system theme" options={THEMES} value={one(THEMES, theme)} onChange={setTheme} /></SettingRow>
        <SettingRow title="Text size"><RadioPills label="Text size" options={SIZES} value={one(SIZES, size)} onChange={setSize} /></SettingRow>
      </SettingsGroup>
      <SettingsGroup title="Accessibility">
        <StoredSwitch name="speech-to-text" title="Speech to text" hint="Talk to Polaris instead of typing" fallback />
      </SettingsGroup>
    </div>
  );
}
