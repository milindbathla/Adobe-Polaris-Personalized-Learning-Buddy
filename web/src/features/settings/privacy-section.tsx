"use client";

import { ChevronRight } from "lucide-react";
import { useState } from "react";
import { HelpDrawer } from "@/components/shell/help-drawer";
import { SettingRow, SettingsGroup } from "./group";
import { AiDataDrawer, IntegrationsDrawer, PolicyDrawer } from "./privacy-drawers";
import { StoredSwitch } from "./experience-section";
import { FaqDrawer, SupportFormDrawer } from "./support-drawers";

/** A row that opens a drawer. */
export function LinkRow({ title, value, onClick }: { title: string; value?: string; onClick: () => void }) {
  return (
    <button type="button" data-no-motion onClick={onClick}
      className="flex min-h-[60px] w-full items-center gap-4 border-b border-fill py-2.5 text-left text-[15.5px] font-semibold text-text last:border-b-0 hover:text-ink">
      <span className="mr-auto">{title}</span>
      {value && <span className="text-sm font-semibold text-muted">{value}</span>}
      <ChevronRight aria-hidden className="size-4 shrink-0 text-faint" />
    </button>
  );
}

type PrivacyPanel = "integrations" | "ai" | "policy";

/** The two permissions are kept in this browser and enforced by lib/privacy.ts. Data sharing has no switch because usage
 *  events (/api/metrics) stay in the app's own database, and the backend has no switch for learning, so AI data opens
 *  its memory controls. */
export function PrivacySection() {
  const [panel, setPanel] = useState<PrivacyPanel | null>(null);
  const close = () => setPanel(null);
  return (
    <div className="grid gap-[22px]">
      <SettingsGroup title="Permissions">
        <StoredSwitch name="microphone" title="Microphone access" hint="Needed for speech to text" fallback />
        <StoredSwitch name="file-access" title="File and folder access" hint="Lets Polaris read documents you upload" fallback />
        <LinkRow title="Third party integrations" value="Manage" onClick={() => setPanel("integrations")} />
      </SettingsGroup>
      <SettingsGroup title="Privacy and security">
        <SettingRow title="Data sharing preferences" hint="Usage events are kept in Polaris's own database and aren't shared with analytics or advertising services">
          <span className="text-sm font-semibold text-muted">Always off</span>
        </SettingRow>
        <LinkRow title="AI data usage preferences" value="Manage" onClick={() => setPanel("ai")} />
        <LinkRow title="Privacy policy" value="Read" onClick={() => setPanel("policy")} />
      </SettingsGroup>
      {panel === "integrations" && <IntegrationsDrawer onClose={close} />}
      {panel === "ai" && <AiDataDrawer onClose={close} />}
      {panel === "policy" && <PolicyDrawer onClose={close} />}
    </div>
  );
}

type SupportPanel = "faq" | "guide" | "issue" | "feedback";

/** FAQs and the guide are written in the app; reports and feedback are saved by the web app (/api/support). */
export function SupportSection() {
  const [panel, setPanel] = useState<SupportPanel | null>(null);
  const close = () => setPanel(null);
  return (
    <>
      <SettingsGroup title="Help and Support">
        <LinkRow title="FAQs" onClick={() => setPanel("faq")} />
        <LinkRow title="How to use Polaris" onClick={() => setPanel("guide")} />
        <LinkRow title="Report an issue" onClick={() => setPanel("issue")} />
        <LinkRow title="Share feedback" onClick={() => setPanel("feedback")} />
      </SettingsGroup>
      {panel === "faq" && <FaqDrawer onClose={close} />}
      {panel === "guide" && <HelpDrawer onClose={close} />}
      {(panel === "issue" || panel === "feedback") && <SupportFormDrawer kind={panel} onClose={close} />}
    </>
  );
}
