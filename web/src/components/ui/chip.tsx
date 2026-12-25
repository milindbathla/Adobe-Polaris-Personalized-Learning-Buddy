import { cn } from "@/lib/cn";

const TONES = {
  solid: "bg-ink text-white",
  soft: "bg-fill text-sub",
  outline: "border border-disabled text-text",
  // Status tones: always shown with a dot and a word, never colour alone.
  info: "gap-1.5 bg-blue-soft text-blue-ink before:size-1.5 before:rounded-full before:bg-current",
  positive: "gap-1.5 bg-teal-soft text-teal-ink before:size-1.5 before:rounded-full before:bg-current",
  notice: "gap-1.5 bg-orange-soft text-orange-ink before:size-1.5 before:rounded-full before:bg-current",
  negative: "gap-1.5 bg-red-soft text-red before:size-1.5 before:rounded-full before:bg-current",
};

export function Chip({ tone = "soft", className, children }: { tone?: keyof typeof TONES; className?: string; children: React.ReactNode }) {
  return (
    <span className={cn("inline-flex h-[22px] items-center rounded-full px-2.5 text-xs font-bold whitespace-nowrap", TONES[tone], className)}>
      {children}
    </span>
  );
}
