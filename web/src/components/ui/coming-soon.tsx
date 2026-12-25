import { Button, type ButtonProps } from "@/components/ui/button";

/** A button for a feature that does not exist yet. It looks off, is skipped by tabbing, and says why on hover. */
export function ComingSoonButton({ children, title = "Coming soon", ...props }: Omit<ButtonProps, "onClick" | "disabled">) {
  return (
    <Button {...props} disabled aria-disabled title={title}>
      {children}
      <span className="sr-only"> (coming soon)</span>
    </Button>
  );
}
