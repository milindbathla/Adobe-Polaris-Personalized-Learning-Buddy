import { cn } from "@/lib/cn";

export function ProgressBar({ value, label, className }: { value: number; label: string; className?: string }) {
  return (
    <div role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}
      className={cn("h-1.5 overflow-hidden rounded-full bg-hover", className)}>
      <div className="grow-x h-full rounded-full bg-text" style={{ width: `${value}%` }} />
    </div>
  );
}

/** How a 0-100 level reads: a word, a chip tone and a bar colour (Adobe's meter colours: green good, orange soon, red urgent). */
export function band(value: number) {
  return value >= 70 ? { word: "Strong", tone: "positive", bar: "bg-teal" } as const
    : value >= 40 ? { word: "Getting there", tone: "notice", bar: "bg-orange" } as const
    : { word: "Needs work", tone: "negative", bar: "bg-red" } as const;
}

/** A bar for a quantity the student changes (mastery, readiness); coloured by band, unlike ProgressBar which is for waiting. */
export function Meter({ value, label, className }: { value: number; label: string; className?: string }) {
  return (
    <div role="meter" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}
      className={cn("h-2.5 overflow-hidden rounded-full bg-fill", className)}>
      <div className={cn("grow-x h-full rounded-full", band(value).bar)} style={{ width: `${value}%` }} />
    </div>
  );
}

export function Ring({ value, size = 44, stroke = 5, arc = "stroke-text", children }: { value: number; size?: number; stroke?: number; arc?: string; children?: React.ReactNode }) {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  return (
    <div className="relative grid shrink-0 place-items-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} className="stroke-hover" />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={stroke} strokeLinecap="round"
          strokeDasharray={c} strokeDashoffset={c * (1 - value / 100)} className={cn("ring-arc", arc)} style={{ "--c": c } as React.CSSProperties} />
      </svg>
      <span className="absolute text-[12px] font-bold">{children ?? `${value}%`}</span>
    </div>
  );
}

/** A row of small blocks, filled up to the value (design: topics mastered). Teal unless a colour class is given. */
export function Blocks({ value, label, count = 10, fill = "bg-teal", empty = "bg-teal-soft", className }: {
  value: number; label: string; count?: number; fill?: string; empty?: string; className?: string;
}) {
  const filled = Math.round((Math.max(0, Math.min(100, value)) / 100) * count);
  return (
    <div role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}
      className={cn("flex gap-[3px]", className)}>
      {Array.from({ length: count }, (_, i) => (
        <span key={i} className={cn("h-2.5 min-w-0 flex-1 rounded-[3px]", i < filled ? cn(fill, "grow-x") : empty)} style={{ "--d": `${i * 50}ms` } as React.CSSProperties} />
      ))}
    </div>
  );
}

/** The one dial of the app: a three-quarter ring of ticks, open at the bottom, with the value inside. Size it with
 *  `className` (a width); `tick` styles each tick; `foot` sits in the opening. The caller names it for screen readers. */
export function TickRing({ ticks = 48, tick, className, foot, children }: {
  ticks?: number;
  tick: (i: number) => React.SVGProps<SVGLineElement>;
  className?: string;
  foot?: React.ReactNode;
  children: React.ReactNode;
}) {
  const width = Math.max(1.6, Math.min(4.2, 270 / ticks)); // many ticks get thinner, so they stay apart
  return (
    // without a foot the empty strip under the opening is cut off, so cards stay short
    <div className={cn("relative mx-auto max-w-full", foot ? "aspect-square" : "aspect-[200/172]", className)}>
      <svg viewBox={foot ? "0 0 200 200" : "0 0 200 172"} aria-hidden className="size-full">
        {Array.from({ length: ticks }, (_, i) => (
          <line key={i} x1={174} y1={100} x2={195} y2={100} strokeWidth={width} strokeLinecap="round"
            transform={`rotate(${135 + (i * 270) / Math.max(1, ticks - 1)} 100 100)`} {...tick(i)} />
        ))}
      </svg>
      <div className="absolute inset-x-0 top-0 grid aspect-square place-content-center text-center">{children}</div>
      {foot && <div className="absolute inset-x-0 bottom-1 flex justify-center">{foot}</div>}
    </div>
  );
}

/** Teal ticks lit up to `filled`, one after another. */
export const tealTicks = (filled: number) => (i: number) => i < filled
  ? { className: "fade-in stroke-teal", style: { animationDelay: `${i * 18}ms` } }
  : { className: "stroke-[#cfe9e5]" };
