import { APP_NAME } from "@/lib/constants";
import "./auth.css";

/** The chrome shared by log in and sign up: the artwork panel, then the brand and folder-tab heading above the card. */
export function AuthShell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="auth-page">
      <section aria-label={`About ${APP_NAME}`} className="auth-about">
        {/* eslint-disable-next-line @next/next/no-img-element -- local artwork */}
        <img src="/images/onboarding/signup-illustration.jpg" alt="Illustration of an open book, a clock and glowing layers floating in a deep blue sky" width={1080} height={1920} />
      </section>
      <main className="auth-main">
        <div className="auth-column">
          <div className="auth-brand">
            {/* eslint-disable-next-line @next/next/no-img-element -- local logo */}
            <img src="/images/polaris-logo.png" alt="" aria-hidden="true" width={64} height={64} />
            <strong translate="no">{APP_NAME}</strong>
          </div>
          <div className="auth-tab">
            <div className="auth-tabLabel"><h1>{title}</h1></div>
            <svg aria-hidden="true" width="76" height="60" viewBox="0 0 76 60"><path d="M0 0H6C17 0 23 3 31 11L56 46C62 55 67 60 76 60H0Z" fill="#FFFFFF" /></svg>
          </div>
          {children}
        </div>
      </main>
    </div>
  );
}
