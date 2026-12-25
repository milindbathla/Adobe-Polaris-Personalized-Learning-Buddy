import { CirclePlay } from "lucide-react";

/** Opens an NPTEL lecture's video in a new tab. */
export function WatchLecture({ href, title }: { href: string; title: string }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" aria-label={`Watch lecture: ${title} (opens in a new tab)`}
      className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-line-strong bg-surface px-3 py-1.5 text-xs font-bold whitespace-nowrap text-ink hover:bg-fill">
      <CirclePlay aria-hidden className="size-4" />Watch lecture
    </a>
  );
}
