import type { Metadata } from "next";
import { ScheduleWeek } from "@/features/journey/schedule-week";

export const metadata: Metadata = { title: "Schedule my week" };

export default function SchedulePage() {
  return <ScheduleWeek />;
}
