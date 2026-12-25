import type { QuizResult } from "../types";

/** Score out of 10 over time: you (solid) against the class (dashed). */
export function TrendChart({ points, currentId }: { points: QuizResult["trend"]; currentId: string }) {
  const x = (i: number) => Math.round((i * 400) / Math.max(1, points.length - 1));
  const y = (v: number) => Math.round(90 - (v - 5) * 14);
  const line = (key: "mine" | "class") => points.map((p, i) => `${x(i)},${y(p[key] ?? 0)}`).join(" ");
  const hasClass = points.some((p) => p.class !== null);
  const summary = points.map((p) => `${p.label}: you ${p.mine}${p.class === null ? "" : `, class ${p.class}`}`).join("; ");

  return (
    <div className="px-2">
      <svg viewBox="0 0 400 110" width="100%" height="110" role="img" aria-label={summary} className="overflow-visible">
        {[20, 55, 90].map((g) => <line key={g} x1="0" y1={g} x2="400" y2={g} className="stroke-fill" />)}
        {hasClass && <polyline points={line("class")} fill="none" strokeWidth="2" strokeDasharray="4 4" className="stroke-disabled" />}
        <polyline points={line("mine")} fill="none" strokeWidth="2.5" strokeLinejoin="round" className="stroke-text" />
        {points.map((p, i) => (
          <circle key={p.quizId} cx={x(i)} cy={y(p.mine)} r={p.quizId === currentId ? 6 : 4} strokeWidth="2"
            className={p.quizId === currentId ? "fill-text stroke-text" : "fill-surface stroke-text"} />
        ))}
      </svg>
      <div className="flex justify-between text-[12px] text-muted">
        {points.map((p) => <span key={p.quizId}>{p.label}</span>)}
      </div>
    </div>
  );
}
