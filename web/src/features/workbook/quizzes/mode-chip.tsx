import { ListChecks, MessagesSquare, Pencil } from "lucide-react";

export const MODES = {
  objective: { label: "Multiple choice", hint: "Pick the right answer", Icon: ListChecks, chip: "bg-blue-soft text-blue-ink", ring: "#bfd3f2" },
  subjective: { label: "Subjective", hint: "Write your answers", Icon: Pencil, chip: "bg-orange-soft text-orange-ink", ring: "#f2d2a6" },
  teachback: { label: "Teach-back", hint: "Explain it to Polaris", Icon: MessagesSquare, chip: "bg-purple-soft text-purple-ink", ring: "#dac7f2" },
};

export type Mode = keyof typeof MODES;

export function ModeChip({ mode }: { mode: Mode }) {
  const { label, Icon, ring } = MODES[mode];
  return (
    <span className="inline-flex h-7 items-center gap-1.5 rounded-full bg-fill pr-2.5 pl-2 text-xs font-bold whitespace-nowrap text-ink" style={{ boxShadow: `inset 0 0 0 1px ${ring}` }}>
      <Icon aria-hidden className="size-3.5" />{label}
    </span>
  );
}
