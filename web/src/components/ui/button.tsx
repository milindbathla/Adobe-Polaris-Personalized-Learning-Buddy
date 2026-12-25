import { cn } from "@/lib/cn";

const VARIANTS = {
  accent: "bg-accent text-white hover:brightness-110",
  primary: "bg-ink text-white hover:bg-text",
  secondary: "border-2 border-line-strong bg-surface text-text hover:bg-fill",
  negative: "bg-red text-white hover:brightness-110",
  ghost: "text-sub hover:bg-hover",
};
const SIZES = {
  sm: "h-8 px-3.5 text-[13px]",
  md: "h-10 px-4 text-sm",
  lg: "h-12 px-6 text-[17px]",
};

export type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: keyof typeof VARIANTS;
  size?: keyof typeof SIZES;
  /** A short wait (about 5 seconds or less): the label becomes a spinner and the button is disabled. */
  pending?: boolean;
};

/** Use buttonClass() to style a <Link> as a button. */
export function buttonClass({ variant = "primary", size = "md", className }: Pick<ButtonProps, "variant" | "size" | "className"> = {}) {
  return cn(
    "inline-flex items-center justify-center gap-2 rounded-full font-bold whitespace-nowrap transition-colors disabled:pointer-events-none disabled:opacity-40",
    VARIANTS[variant], SIZES[size], className,
  );
}

export function Button({ variant, size, className, type = "button", pending, disabled, children, ...props }: ButtonProps) {
  return (
    <button type={type} className={buttonClass({ variant, size, className })} disabled={disabled || pending} aria-busy={pending || undefined} {...props}>
      {pending ? (
        <>
          <span aria-hidden className="size-4 animate-spin rounded-full border-2 border-current/40 border-t-current" />
          <span className="sr-only">{children}</span>
        </>
      ) : children}
    </button>
  );
}
