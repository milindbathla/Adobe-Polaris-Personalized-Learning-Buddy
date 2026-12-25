import { cn } from "@/lib/cn";

/** Buddy's star (from the design), used wherever Buddy asks, answers or makes something. */
export function BuddyMark({ size = 24, className, ...props }: React.ImgHTMLAttributes<HTMLImageElement> & { size?: number }) {
  // eslint-disable-next-line @next/next/no-img-element -- a tiny local mark that is sized by its class
  return <img src="/images/polaris-star.png" alt="" aria-hidden width={size} height={size} {...props} className={cn("inline-block shrink-0 object-contain", className)} />;
}
