import type { Metadata } from "next";
import { BottomTabs } from "@/components/shell/bottom-tabs";
import { Sidebar } from "@/components/shell/sidebar";
import { TopBar } from "@/components/shell/top-bar";
import { AskBuddy } from "@/features/ask-buddy/ask-buddy";
import { RoadmapOverview } from "@/features/onboarding/roadmap/roadmap-overview";

export const metadata: Metadata = { title: "Goals" };

/** The app's own header and sidebar (as in the (app) layout), around the one-time roadmap overview. */
export default function OnboardingRoadmapPage() {
  return (
    <div className="obr-root flex min-h-dvh flex-col bg-surface">
      <TopBar />
      <div className="flex flex-1">
        <Sidebar />
        <main className="obr-main mr-0 mb-0 flex min-w-0 flex-1 flex-col rounded-2xl md:mr-3 md:mb-3">
          <RoadmapOverview />
        </main>
      </div>
      <BottomTabs />
      <AskBuddy />
    </div>
  );
}
