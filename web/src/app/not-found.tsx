import { Home, Route } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { buttonClass } from "@/components/ui/button";
import { APP_NAME, ROUTES } from "@/lib/constants";

export const metadata: Metadata = { title: "Page not found" };

/** 404: any route that does not exist, and any page that calls notFound() (an unknown course, a missing quiz). */
export default function NotFound() {
  return (
    <main className="relative grid min-h-dvh place-items-center overflow-hidden bg-page px-4">
      <div aria-hidden className="pointer-events-none absolute inset-0 bg-[radial-gradient(60%_50%_at_50%_40%,rgba(124,77,255,.10),transparent_70%)]" />
      <div className="relative grid max-w-[520px] justify-items-center gap-4 text-center">
        {/* eslint-disable-next-line @next/next/no-img-element -- local logo */}
        <img src="/images/polaris-logo.png" alt="" aria-hidden className="size-16 object-contain" />
        <p className="text-[64px] leading-none font-black tracking-tight text-ink tabular-nums">404</p>
        <h1 className="text-2xl font-extrabold text-ink">This page went off the map</h1>
        <p className="text-base text-sub">
          The link may be old, or the page was moved. Your plan, notes and progress are all where you left them.
        </p>
        <div className="mt-2 flex flex-wrap justify-center gap-2">
          <Link href={ROUTES.dashboard} className={buttonClass()}><Home className="size-4" />Back to {APP_NAME}</Link>
          <Link href={ROUTES.roadmap} className={buttonClass({ variant: "secondary" })}><Route className="size-4" />Open your goals</Link>
        </div>
      </div>
    </main>
  );
}
