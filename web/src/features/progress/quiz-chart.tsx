"use client";

import { ROUTES } from "@/lib/constants";
import { Panel } from "./panel";
import type { ProgressData } from "./types";

const W = 300;
const H = 100;

/** Quiz scores out of 10 as a line, with the average dashed and the lowest score marked. */
export function QuizChart({ quiz }: { quiz: ProgressData["quiz"] }) {
  const { points, average, delta } = quiz;
  const x = (i: number) => (points.length > 1 ? 4 + (i * (W - 8)) / (points.length - 1) : W / 2);
  const y = (score: number) => H - 4 - (score / 10) * (H - 8);
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(i)} ${y(p.mine)}`).join(" ");
  const low = points.length > 1 ? points.reduce((a, p) => (p.mine < a.mine ? p : a)) : null;
  const aside = points.length < 2 ? (points.length ? "one result so far" : "no results yet")
    : delta === 0 ? "level with your first" : `${delta > 0 ? "up" : "down"} ${Math.abs(delta)} on your first`;

  return (
    <Panel id="quiz-heading" title="Quizzes" aside={aside} href={`${ROUTES.workbook}?tab=quizzes`}>
      <p>
        <span className="block text-xs text-muted">Average</span>
        <b className="text-[28px] font-extrabold text-ink tabular-nums">{points.length ? average.toFixed(1) : "—"}</b>
        <span className="ml-1 text-xs text-muted">/ 10</span>
        <span className="block text-xs text-muted">{low ? `Lowest: ${low.number}, ${low.topic}, ${low.mine}` : points.length ? points[0].topic : "Finish a quiz and its score shows here."}</span>
      </p>
      {points.length > 0 && (
        <div className="mt-auto">
          <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Quiz scores out of 10: ${points.map((p) => `${p.number} ${p.mine}`).join(", ")}`} className="w-full overflow-visible">
            {points.length > 1 && <path d={`${line} L${x(points.length - 1)} ${H} L${x(0)} ${H} Z`} fill="#7479dd" opacity={0.12} />}
            <line x1={0} x2={W} y1={y(average)} y2={y(average)} stroke="#ee9b50" strokeDasharray="3 3" />
            <path d={line} fill="none" stroke="#4f53c0" strokeWidth={2} strokeLinejoin="round" />
            {points.map((p, i) => (
              <circle key={p.id} cx={x(i)} cy={y(p.mine)} r={3} fill={p === low ? "#ee9b50" : "#fff"} stroke={p === low ? "#ee9b50" : "#4f53c0"} strokeWidth={1.5}>
                <title>{`${p.code} ${p.number}, ${p.topic}, ${p.takenAt}: ${p.mine} / 10`}</title>
              </circle>
            ))}
          </svg>
          <p className="mt-1.5 flex justify-between text-[11px] text-muted">
            <span>{points[0].number}</span>{points.length > 1 && <span>{points[points.length - 1].number}</span>}
          </p>
        </div>
      )}
    </Panel>
  );
}
