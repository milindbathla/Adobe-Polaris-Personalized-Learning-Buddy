import Link from "next/link";
import type { MouseEvent, ReactNode } from "react";
import "./frame.css";

export type BackTab = {
  num: string;
  label: string;
  aria: string;
  href: string;
  width: string;
  offset: number;
  color: string;
  /** For a step that is not a page of its own: runs in place of following `href`. */
  onClick?: () => void;
};

const SLOPE = "M0 0H6C17 0 23 3 31 11L56 46C62 55 67 60 76 60H0Z";

function Slope({ height, fill }: { height: number; fill: string }) {
  return (
    <svg aria-hidden="true" width="46" height={height} viewBox="0 0 76 60" preserveAspectRatio="none" className="obwf-slope">
      <path d={SLOPE} fill={fill} />
    </svg>
  );
}

/** The folder stack every one of these steps sits in: finished steps behind, the current one in front. */
export function OnboardingFrame({
  back,
  num,
  name,
  offset,
  cardClassName = "",
  children,
}: {
  back: BackTab[];
  num: string;
  name: string;
  offset: number;
  cardClassName?: string;
  children: ReactNode;
}) {
  return (
    <main className={`obwf-page obwf-grain`}>
      <div className="obwf-stack">
        <nav aria-label="Completed onboarding steps" className="obwf-nav">
          {back.map(({ onClick, ...tab }) => {
            const go = onClick && ((e: MouseEvent) => { e.preventDefault(); onClick(); });
            return (
            <div key={tab.num} className="obwf-layer" style={{ width: tab.width }}>
              <div className="obwf-tabRow" style={{ marginLeft: tab.offset }}>
                <Link className="obwf-tab" href={tab.href} onClick={go} aria-label={tab.aria} style={{ background: tab.color }}>
                  <span className="obwf-tabNum">{tab.num}</span>
                  {tab.label}
                </Link>
                <Slope height={34} fill={tab.color} />
              </div>
              <Link className="obwf-layerBody" href={tab.href} onClick={go} tabIndex={-1} aria-hidden="true" style={{ background: tab.color }} />
            </div>
            );
          })}
        </nav>
        <div className="obwf-front">
          <div className="obwf-activeRow" style={{ marginLeft: offset }} aria-current="step">
            <div className="obwf-active">
              <p>
                <span className="obwf-activeNum">{num}</span>
                {name}
              </p>
            </div>
            <Slope height={44} fill="#FFFFFF" />
          </div>
          <section aria-labelledby="q" className={`obwf-card ${cardClassName}`}>
            {children}
          </section>
        </div>
      </div>
    </main>
  );
}

export function Question({ children }: { children: ReactNode }) {
  return (
    <div className="obwf-question">
      <h1 id="q">{children}</h1>
    </div>
  );
}
