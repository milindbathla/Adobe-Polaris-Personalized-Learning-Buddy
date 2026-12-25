import Link from "next/link";
import { buttonClass } from "@/components/ui/button";
import { CountUp } from "@/components/ui/count-up";
import { cn } from "@/lib/cn";
import { ROUTES } from "@/lib/constants";
import type { Topic } from "../types";
import { isWeak, weakestFirst } from "./topics";

const COLUMNS = "grid grid-cols-[minmax(0,1fr)_56px_44px_80px] gap-2 sm:grid-cols-[minmax(0,1fr)_96px_80px_96px] sm:gap-3";
const LEVELS = ["Weak", "Weak", "Okay", "Strong", "Strong"];

export function TopicTable({ topics, quizId }: { topics: Topic[]; quizId: string }) {
  return (
    <section>
      <div className={cn(COLUMNS, "px-1 pb-2 text-[12px] font-bold tracking-wide text-muted")}>
        <span>TOPICS, WEAKEST FIRST</span><span>STRENGTH</span><span>QUIZ ACC.</span><span />
      </div>
      {weakestFirst(topics).map((t, i) => {
        const weak = isWeak(t);
        return (
          <div key={t.name} className={cn(COLUMNS, "mb-1.5 items-center rounded-xl border-[1.5px] px-3 py-2.5",
            weak ? "border-text" : "border-transparent bg-page")}>
            <span className="grid min-w-0">
              <span className={cn("truncate text-[15px]", weak ? "font-extrabold text-ink" : "text-sub")}>{t.name}</span>
              <span className="text-xs text-muted">{t.lastPractised}</span>
            </span>
            <span className="grid gap-1">
              <span className="h-1.5 overflow-hidden rounded-full bg-line">
                <span className={cn("grow-x block h-full", weak ? "bg-faint" : "bg-text")} style={{ width: `${t.strength * 20}%`, "--d": `${i * 60}ms` } as React.CSSProperties} />
              </span>
              <span className="text-[12px] text-muted">{LEVELS[t.strength - 1]}</span>
            </span>
            <span className="text-sm font-bold tabular-nums"><CountUp value={t.accuracy} suffix="%" /></span>
            {quizId && (
              <Link href={ROUTES.quiz(quizId)} aria-label={`${weak ? "Practise" : "Review"} ${t.name}`} className={buttonClass({ variant: "secondary", size: "sm" })}>
                {weak ? "Practise" : "Review"}
              </Link>
            )}
          </div>
        );
      })}
    </section>
  );
}
