import type { CSSProperties } from "react";

/** The header band of every tab but the dashboard: the faint dot grid on the page colour, fading out at the bottom.
 *  Shared by the Goals, Timeline and Workbook headers. */
export const BANNER: CSSProperties = {
  backgroundColor: "rgb(var(--fade-rgb))",
  backgroundImage: [
    "linear-gradient(180deg, rgb(var(--fade-rgb) / 0) 45%, rgb(var(--fade-rgb)) 100%)",
    "radial-gradient(rgba(120,60,50,0.13) 1px, transparent 1.2px)",
  ].join(", "),
  backgroundSize: "auto, 10px 10px",
};
