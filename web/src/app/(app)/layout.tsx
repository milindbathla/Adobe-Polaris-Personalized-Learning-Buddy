import { BottomTabs } from "@/components/shell/bottom-tabs";
import { MetricsBeacon } from "@/components/shell/metrics-beacon";
import { RiseOnce } from "@/components/shell/rise-once";
import { Sidebar } from "@/components/shell/sidebar";
import { AskBuddy } from "@/features/ask-buddy/ask-buddy";
import { TopBar } from "@/components/shell/top-bar";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col bg-surface">
      <TopBar />
      <div className="flex flex-1">
        <Sidebar />
        {/* overflow-clip keeps full-bleed headers inside the rounded corners without breaking sticky children. */}
        <main data-app className="mr-0 mb-0 min-w-0 md:mr-3 md:mb-3 flex-1 overflow-clip rounded-2xl border border-[#ededed] bg-page px-8 pt-7 pb-6">
          {children}
        </main>
      </div>
      <BottomTabs />
      {/* Every Ask box opens this modal; the replies come from the orchestrator (CHAT-002). */}
      <AskBuddy />
      <MetricsBeacon />
      <RiseOnce />
    </div>
  );
}
