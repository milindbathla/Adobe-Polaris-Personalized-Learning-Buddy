import { CountUp } from "@/components/ui/count-up";
import { TickRing } from "@/components/ui/progress";
import { cn } from "@/lib/cn";
import type { Semester } from "./types";

export const topicTotals = (s: Semester) => ({
  total: s.courses.reduce((sum, c) => sum + c.topicsTotal, 0),
  done: s.courses.reduce((sum, c) => sum + c.topicsDone, 0),
});

export const STATE_LABEL = { completed: "Completed", current: "In progress", planned: "Planned" };

const BADGE = {
  current: "border-[#bfe3de] text-[#2c7f75]",
  completed: "border-text bg-text! text-white",
  planned: "border-line-strong text-sub",
};

export function SemesterSummary({ semester }: { semester: Semester }) {
  const { total, done } = topicTotals(semester);
  const { status } = semester;
  const count = semester.courses.length;
  const untracked = status === "current" && !done;
  const value = status === "completed" ? semester.spi : untracked ? "—" : `${status === "current" && total ? Math.floor((done / total) * 100) : 0}%`;
  const pct = /^(\d+)%$/.exec(value ?? "")?.[1];
  const label = untracked ? "not tracked yet" : { completed: "SPI", current: "done", planned: "not started" }[status];
  // One bar per topic along the half circle, as many filled as topics mastered.
  const filled = status === "planned" ? 0 : status === "completed" ? total : done;
  const percent = total ? (filled / total) * 100 : 0;
  const subjects = `${count} subject${count === 1 ? "" : "s"}`;
  const topics = {
    current: untracked ? `${subjects} · ${total} topics` : `${done} of ${total} topics mastered`,
    completed: `${subjects} · ${total} topics`,
    planned: `${subjects} · ${total} topics ahead`,
  }[status];

  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-[14px] border border-[#ddeeeb] bg-[#f0f8f7] p-4">
      <div className="flex items-center justify-between">
        <h3 className="text-base font-bold">Semester {semester.n}</h3>
        <span className={cn("rounded-full border bg-surface px-2.5 py-[3px] text-[12px] font-bold", BADGE[status])}>{STATE_LABEL[status]}</span>
      </div>
      {/* the card can be stretched to its neighbour: the ring sits in the middle of the free space */}
      <div className="flex flex-1 flex-col justify-center gap-2">
      <div role="progressbar" aria-label={`Semester ${semester.n} topics mastered`} aria-valuenow={Math.round(percent)} aria-valuemin={0} aria-valuemax={100}
        className="w-full">
        {/* one tick per topic, as many filled as topics mastered */}
        <TickRing ticks={total || 48} className="w-[148px]" tick={(i) => ({ className: i < filled ? "fade-in stroke-teal" : "stroke-[#cfe9e5]" })}>
          <b className="block text-[28px] leading-none tracking-[-0.02em]">
            {pct
              ? <><span aria-hidden><CountUp value={Number(pct)} suffix="%" /></span><span className="sr-only">{value}</span></>
              : value}
          </b>
          <span className="mt-1 block text-[11px] text-muted">{label}</span>
        </TickRing>
      </div>
      <p className="text-center text-[13px] text-sub">{topics}</p>
      </div>
      <dl className="mt-auto flex justify-between gap-2 border-t border-teal/20 pt-2.5 text-center">
        {semester.facts.map((f) => (
          <div key={f.label} className="flex min-w-0 flex-1 flex-col-reverse">
            <dt className="text-[12px] text-muted">{f.label}</dt>
            <dd className="text-sm font-bold">{f.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
