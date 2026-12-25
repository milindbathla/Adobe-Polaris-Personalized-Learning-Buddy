"use client";

import { useEffect, useState } from "react";

const PROVIDERS = [["microsoft", "Microsoft"], ["google", "Google"], ["apple", "Apple"]] as const;
const ERRORS: Record<string, string> = {
  provider_off: "That sign-in isn’t switched on here yet.",
  oauth_failed: "That sign-in didn’t work. Try again, or use your email.",
};

/** Microsoft, Google and Apple. A provider shows only when the server has its keys (and then the "Or" divider with it); with none set up nothing shows. */
export function SsoButtons({ verb }: { verb: string }) {
  const [on, setOn] = useState<Record<string, boolean>>({});
  const [error, setError] = useState("");
  useEffect(() => {
    void fetch("/api/auth/providers").then((r) => (r.ok ? r.json() : {})).then(setOn).catch(() => undefined);
    setError(ERRORS[new URLSearchParams(window.location.search).get("error") ?? ""] ?? "");
  }, []);
  const live = PROVIDERS.filter(([id]) => on[id]);
  return (
    <>
      {live.length > 0 && (
        <>
          <div className="auth-or"><span /><span>Or</span><span /></div>
          <div className="auth-sso">
            {live.map(([id, name]) => <a key={id} href={`/api/auth/oauth/${id}/start`} data-no-motion>{verb} with {name}</a>)}
          </div>
        </>
      )}
      {error && <p role="alert" className="auth-err"><span aria-hidden="true">!</span>{error}</p>}
    </>
  );
}
