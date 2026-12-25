import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import { cn } from "@/lib/cn";

export type AlertTone = "info" | "success" | "warning" | "error";

const LOOK: Record<AlertTone, { box: string; Icon: typeof Info }> = {
  info: { box: "border-[#c7d2fe] bg-[#eef2ff] text-[#1e3a8a]", Icon: Info },
  success: { box: "border-[#bbf7d0] bg-[#f0fdf4] text-[#14532d]", Icon: CheckCircle2 },
  warning: { box: "border-[#fde68a] bg-[#fffbeb] text-[#78350f]", Icon: AlertTriangle },
  error: { box: "border-[#fecaca] bg-[#fef2f2] text-[#7f1d1d]", Icon: AlertCircle },
};

/** A message that belongs to one place on the screen (a form, a panel): it stays until the situation changes,
 *  unlike a toast. Errors and warnings are announced (role alert); info and success politely (role status). */
export function InlineAlert({ tone = "info", title, children, action, onDismiss, className }: {
  tone?: AlertTone;
  title?: React.ReactNode;
  children?: React.ReactNode;
  action?: React.ReactNode;
  onDismiss?: () => void;
  className?: string;
}) {
  const { box, Icon } = LOOK[tone];
  return (
    <div role={tone === "error" || tone === "warning" ? "alert" : "status"} className={cn("flex items-start gap-3 rounded-xl border px-3.5 py-3 text-sm", box, className)}>
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0" />
      <div className="grid min-w-0 flex-1 gap-0.5">
        {title && <p className="font-bold">{title}</p>}
        {children && <div className="leading-snug opacity-90">{children}</div>}
        {action && <div className="mt-1.5 flex flex-wrap gap-2">{action}</div>}
      </div>
      {onDismiss && (
        <button type="button" aria-label="Dismiss" onClick={onDismiss} className="grid size-6 shrink-0 place-items-center rounded-full hover:bg-black/5">
          <X className="size-3.5" />
        </button>
      )}
    </div>
  );
}
