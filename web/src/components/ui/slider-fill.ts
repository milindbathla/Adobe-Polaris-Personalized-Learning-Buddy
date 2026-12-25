import type { CSSProperties } from "react";

/** Style for an input with class "slider": how far along the bar the handle is, matching its 14px width. */
export function sliderFill(value: number, min = 0, max = 100) {
  const share = max > min ? Math.min(1, Math.max(0, (value - min) / (max - min))) : 0;
  return { "--fill": `calc(${share * 100}% + ${7 - share * 14}px)` } as CSSProperties;
}
