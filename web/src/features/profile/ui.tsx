"use client";

import Image from "next/image";
import { useId } from "react";
import { cn } from "@/lib/cn";

/** Text fields draw their own focus border (the global ring is switched off for them). */
export const INPUT = "h-10 w-full rounded-lg border border-line-strong bg-surface px-3 text-sm font-medium text-ink placeholder:text-muted hover:border-faint focus:border-[#2f5bea] aria-[invalid=true]:border-dashed aria-[invalid=true]:border-ink aria-[invalid=true]:bg-page";
export const LABEL = "text-[13px] font-bold text-ink";
export const EYEBROW = "text-[12px] font-bold tracking-wide text-muted uppercase";

export function TabHeading({ title, hint, children }: { title: string; hint?: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 className="text-[22px] leading-7 font-extrabold text-ink">{title}</h2>
        {hint && <p className="mt-0.5 max-w-[640px] text-[13.5px] text-sub">{hint}</p>}
      </div>
      {children}
    </div>
  );
}

/** Label, input and error text, tied together with ids. The error is read out with the field. */
export function TextField({ label, error, className, inputClassName, "aria-describedby": describedBy, ...input }: Omit<React.InputHTMLAttributes<HTMLInputElement>, "id"> & {
  label: string;
  error?: string;
  inputClassName?: string;
}) {
  const id = useId();
  const errId = `${id}-err`;
  return (
    <div className={cn("grid min-w-0 gap-1.5", className)}>
      <label htmlFor={id} className={LABEL}>{label}</label>
      <input id={id} {...input} aria-invalid={error ? true : undefined} aria-describedby={[describedBy, error ? errId : ""].filter(Boolean).join(" ") || undefined} className={cn(INPUT, inputClassName)} />
      {error && <FieldError id={errId}>{error}</FieldError>}
    </div>
  );
}

export function FieldError({ id, children }: { id: string; children: React.ReactNode }) {
  return (
    <p id={id} className="flex items-center gap-1.5 text-xs font-semibold text-ink">
      <span aria-hidden className="grid size-4 shrink-0 place-items-center rounded-full bg-ink text-[12px] leading-none text-white">!</span>
      {children}
    </p>
  );
}

export function SelectField({ label, value, onChange, options, name, className }: {
  label: string; value: string; onChange: (v: string) => void; options: ReadonlyArray<string | { value: string; label: string }>; name?: string; className?: string;
}) {
  const id = useId();
  return (
    <div className={cn("grid min-w-0 gap-1.5", className)}>
      <label htmlFor={id} className={LABEL}>{label}</label>
      <select id={id} name={name} value={value} onChange={(e) => onChange(e.target.value)} className={cn(INPUT, "pr-8")}>
        {options.map((o) => {
          const v = typeof o === "string" ? o : o.value;
          return <option key={v} value={v}>{typeof o === "string" ? o : o.label}</option>;
        })}
      </select>
    </div>
  );
}

/** A pill that is on or off. */
export function ToggleChip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" aria-pressed={on} data-no-motion onClick={onClick}
      className={cn("inline-flex h-9 items-center gap-1.5 rounded-full border px-3.5 text-[13px] font-bold", on ? "border-[#2f5bea] bg-[#2f5bea] text-white" : "border-line-strong bg-surface text-sub hover:border-ink hover:text-ink")}>
      {children}
    </button>
  );
}

/** One choice out of a few, as a row of buttons (the boards' "sg" group). */
export function ChoiceGroup<T extends string>({ label, options, value, onChange }: {
  label: string; options: ReadonlyArray<T>; value: T; onChange: (v: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap gap-0.5 rounded-full bg-fill p-[3px]">
      {options.map((o) => (
        <button key={o} type="button" aria-pressed={o === value} data-no-motion onClick={() => onChange(o)}
          className={cn("h-9 rounded-full px-3.5 text-[13px] font-bold", o === value ? "bg-surface text-ink shadow-sm" : "text-sub hover:text-ink")}>
          {o}
        </button>
      ))}
    </div>
  );
}

/** On/off switch. Give it a visible label by id, or an aria-label. */
export function Switch({ on, onChange, label, labelledBy }: { on: boolean; onChange: (on: boolean) => void; label?: string; labelledBy?: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} aria-labelledby={labelledBy} data-no-motion onClick={() => onChange(!on)}
      className={cn("relative h-[26px] w-11 shrink-0 rounded-full transition-colors", on ? "bg-[#2f5bea]" : "bg-dots")}>
      <span aria-hidden className={cn("absolute top-[3px] left-[3px] size-5 rounded-full bg-white shadow transition-transform", on && "translate-x-[18px]")} />
    </button>
  );
}

export function Spinner() {
  return <span aria-hidden className="size-4 animate-spin rounded-full border-[2.5px] border-current border-r-transparent" />;
}

/** The photo if there is one (a local preview, so no image optimisation), otherwise the initials. */
export function Avatar({ photo, initials, name, size, className }: { photo: string; initials: string; name: string; size: number; className?: string }) {
  const box = { width: size, height: size };
  return photo ? (
    <Image src={photo} alt={`Profile photo of ${name}`} unoptimized width={size} height={size} style={box} className={cn("shrink-0 rounded-full object-cover", className)} />
  ) : (
    <div role="img" aria-label={`Profile picture: initials ${initials}`} style={{ ...box, fontSize: size * 0.35 }}
      className={cn("grid shrink-0 place-items-center rounded-full bg-ink font-bold text-white", className)}>
      <span aria-hidden>{initials}</span>
    </div>
  );
}
