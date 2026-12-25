"use client";

import { useEffect, useRef } from "react";

/** How tall the goals and to-do column is with the goal list folded, whether or not it is folded now. */
function foldedHeight(column: HTMLElement) {
  const [goals, todo] = column.children as unknown as HTMLElement[];
  if (!goals || !todo?.lastElementChild) return 0;
  let goalsHeight = goals.offsetHeight - (goals.querySelector<HTMLElement>("#goals-more")?.offsetHeight ?? 0);
  // unfolded, the first goals also show their progress bars
  if (goals.querySelector('[aria-controls="goals-more"][aria-expanded="true"]')) {
    goals.querySelector("ul")?.querySelectorAll<HTMLElement>('[role="progressbar"]').forEach((bar) => {
      goalsHeight -= bar.offsetHeight + parseFloat(getComputedStyle(bar.parentElement!).rowGap);
    });
  }
  // the to-do card stretches to fill the row, so its own height is read from its content
  const style = getComputedStyle(todo);
  const todoHeight = todo.lastElementChild.getBoundingClientRect().bottom - todo.getBoundingClientRect().top
    + parseFloat(style.paddingBottom) + parseFloat(style.borderBottomWidth);
  return Math.round(goalsHeight + parseFloat(getComputedStyle(column).rowGap) + todoHeight);
}

/** The schedule beside the goals and to-do cards. Its box is at least as tall as that column is folded (--side), so
 *  their bottoms line up, and it does not grow when the goal list is unfolded. */
export function ScheduleRow({ schedule, children }: { schedule: React.ReactNode; children: React.ReactNode }) {
  const row = useRef<HTMLDivElement>(null);
  const column = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const side = column.current!;
    const measure = () => {
      const height = foldedHeight(side);
      if (height) row.current?.style.setProperty("--side", `${height}px`);
    };
    const sizes = new ResizeObserver(measure);
    // the cards fill in after loading, so the parts watched are picked up again on each change
    const watch = () => {
      sizes.disconnect();
      side.querySelectorAll(":scope > *, :scope > * > *, #goals-more").forEach((el) => sizes.observe(el));
      measure();
    };
    const changes = new MutationObserver(watch);
    changes.observe(side, { subtree: true, childList: true, attributes: true, attributeFilter: ["aria-expanded"] });
    watch();
    return () => { sizes.disconnect(); changes.disconnect(); };
  }, []);
  return (
    <div ref={row} className="grid grid-cols-1 gap-5 xl:grid-cols-12 xl:items-start">
      {schedule}
      <div ref={column} className="grid min-w-0 gap-5 md:grid-cols-2 xl:col-span-4 xl:flex xl:flex-col xl:self-stretch">
        {children}
      </div>
    </div>
  );
}
