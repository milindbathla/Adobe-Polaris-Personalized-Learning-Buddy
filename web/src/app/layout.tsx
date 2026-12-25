import type { Metadata } from "next";
import Script from "next/script";
import { Appearance } from "@/components/appearance";
import { Toaster } from "@/components/ui/toast";
import { APP_NAME } from "@/lib/constants";
import { demoClockScript } from "@/lib/demo-clock";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: APP_NAME, template: `%s · ${APP_NAME}` },
  description: "Study planner, adviser and AI companion for university students.",
};

/** Runs before first paint so a saved dark theme or text size doesn't flash the light default. Same keys as
 *  features/settings/use-stored-choice.ts. */
const APPLY_APPEARANCE = `(function(){try{var g=function(k){return localStorage.getItem("settings:"+k)};var e=document.documentElement;e.dataset.theme=g("theme")==="Dark"&&!/^\\/(login|signup|onboarding)(\\/|$)/.test(location.pathname)?"dark":"light";e.dataset.textSize=(g("text-size")||"Default").toLowerCase()}catch(x){}})()`;

/** DEMO_TODAY: the browser's clock moved like the server's (src/lib/demo-clock.ts); empty when there is no override. */
const DEMO_CLOCK = demoClockScript(Number((globalThis as { __demoClock?: number }).__demoClock) || 0);

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className="antialiased" data-theme="light" data-text-size="default" suppressHydrationWarning>
      <body className="min-h-dvh">
        <Script id="appearance" strategy="beforeInteractive" dangerouslySetInnerHTML={{ __html: APPLY_APPEARANCE }} />
        {DEMO_CLOCK && <Script id="demo-clock" strategy="beforeInteractive" dangerouslySetInnerHTML={{ __html: DEMO_CLOCK }} />}
        <Appearance />
        {children}
        <Toaster />
      </body>
    </html>
  );
}
