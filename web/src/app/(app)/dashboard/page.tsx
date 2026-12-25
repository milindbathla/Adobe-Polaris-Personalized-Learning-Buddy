import type { Metadata } from "next";
import { AssignmentsCard } from "@/features/dashboard/assignments-card";
import { GoalsCard } from "@/features/dashboard/goals-card";
import { Hero } from "@/features/dashboard/hero";
import { MainGoalCard } from "@/features/dashboard/main-goal-card";
import { ResumeCards } from "@/features/dashboard/resume-cards";
import { RoadmapCard } from "@/features/dashboard/roadmap-card";
import { ScheduleCard } from "@/features/dashboard/schedule-card";
import { ScheduleRow } from "@/features/dashboard/schedule-row";

export const metadata: Metadata = { title: "Dashboard" };

export default function DashboardPage() {
  return (
    <div className="flex flex-col gap-6">
      <Hero />
      <div className="relative -mt-5 grid grid-cols-1 gap-5 xl:grid-cols-12">
        <ResumeCards className="min-w-0 xl:col-span-8" />
        <MainGoalCard className="xl:col-span-4 xl:mt-[38px]" />
      </div>
      <ScheduleRow schedule={<ScheduleCard className="min-w-0 xl:col-span-8 xl:min-h-(--side)" />}>
        <GoalsCard />
        <AssignmentsCard />
      </ScheduleRow>
      <RoadmapCard />
    </div>
  );
}
