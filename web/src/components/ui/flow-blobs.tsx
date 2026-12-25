import { cn } from "@/lib/cn";

/** Idea 14: soft violet, gold and pink glows drift slowly behind a coloured top band. Decoration only; the drift is
 *  switched off for people who ask for reduced motion (see globals.css). Put it right after the band's gradient layer;
 *  it fades into the page colour at the bottom like the band does. */
export function FlowBlobs({ className }: { className?: string }) {
  return (
    <div aria-hidden data-banner-glow className={cn("pointer-events-none absolute inset-0 overflow-hidden", className)}>
      <span className="flow-blob flow-b1" />
      <span className="flow-blob flow-b2" />
      <span className="flow-blob flow-b3" />
      <span className="absolute inset-0" style={{ background: "linear-gradient(180deg,rgb(var(--fade-rgb) / 0) 0%,rgb(var(--fade-rgb) / 0.5) 58%,rgb(var(--fade-rgb)) 100%)" }} />
    </div>
  );
}
