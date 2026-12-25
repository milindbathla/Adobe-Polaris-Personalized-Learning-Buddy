import { BuddyMark } from "@/components/ui/buddy-mark";
import { ASSISTANT_NAME } from "@/lib/constants";
import { cn } from "@/lib/cn";

/** One chat turn from Buddy: avatar and speech bubble. */
export function BuddyRow({ className, children }: { className?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start gap-3">
      <span className="grid size-8 shrink-0 place-items-center rounded-full bg-text text-white">
        <BuddyMark size={15} aria-hidden />
        <span className="sr-only">{ASSISTANT_NAME}:</span>
      </span>
      <div className={cn("min-w-0 rounded-[18px] rounded-tl-[4px] border border-hover bg-surface p-4", className)}>{children}</div>
    </div>
  );
}
