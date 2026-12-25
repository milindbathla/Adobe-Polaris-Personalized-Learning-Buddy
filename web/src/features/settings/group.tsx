import { useId } from "react";
import { cn } from "@/lib/cn";
import { EYEBROW } from "@/features/profile/ui";

/** A titled group of settings rows (the boards' small caps label above a bordered panel). */
export function SettingsGroup({ title, children, className }: { title: string; children: React.ReactNode; className?: string }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className={cn("grid gap-2", className)}>
      <h2 id={id} className={cn(EYEBROW, "ml-0.5")}>{title}</h2>
      <div className="rounded-2xl border border-line bg-surface px-[18px]">{children}</div>
    </section>
  );
}

/** One row: a name, an optional hint, and the control on the right. */
export function SettingRow({ id, title, hint, children, className }: { id?: string; title: string; hint?: string; children?: React.ReactNode; className?: string }) {
  return (
    <div className={cn("flex min-h-[60px] flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-fill py-2.5 text-[15.5px] font-semibold text-text last:border-b-0", className)}>
      <span className="grid min-w-0 gap-0.5">
        <span id={id}>{title}</span>
        {hint && <span className="text-[13px] font-medium text-muted">{hint}</span>}
      </span>
      {children}
    </div>
  );
}
