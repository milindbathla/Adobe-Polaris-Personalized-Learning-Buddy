import { cn } from "@/lib/cn";

export function Card({ className, ...props }: React.HTMLAttributes<HTMLElement>) {
  return <section className={cn("rounded-2xl border border-line bg-surface p-5", className)} {...props} />;
}
