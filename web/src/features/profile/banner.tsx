import { cn } from "@/lib/cn";

/** Full-bleed header band for Profile and Settings (cancels the main panel's padding, like the dashboard hero). */
export function Banner({ label, className, children }: { label: string; className?: string; children: React.ReactNode }) {
  return (
    <section aria-label={label} className={cn("relative -mx-8 -mt-7 overflow-hidden px-8 pt-8 pb-10", className)}>
      <div
        aria-hidden
        className="absolute inset-0"
        style={{
          maskImage: "linear-gradient(180deg, #000 0%, rgba(0,0,0,0.6) 45%, transparent 85%)",
          backgroundImage: "radial-gradient(rgba(120,60,50,0.13) 1px, transparent 1.2px)",
          backgroundSize: "10px 10px",
        }}
      />
      <div className="relative">{children}</div>
    </section>
  );
}
