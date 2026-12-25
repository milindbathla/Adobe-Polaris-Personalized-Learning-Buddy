"use client";

import { useCountUp } from "@/hooks/use-count-up";

/** A number that counts up from 0 when it scrolls into view. Wrap any % or count: <CountUp value={29} suffix="%" />. */
export function CountUp({ value, suffix = "", decimals = 0, ms, className }: {
  value: number; suffix?: string; decimals?: number; ms?: number; className?: string;
}) {
  const { value: v, ref } = useCountUp<HTMLSpanElement>(value, ms);
  return <span ref={ref} className={className}>{v.toFixed(decimals)}{suffix}</span>;
}
