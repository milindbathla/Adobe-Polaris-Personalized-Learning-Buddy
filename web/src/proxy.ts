import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Page guard, so the path can't be skipped: app pages need a student, onboarding needs an account without one.
 * Proxy runs separately from the app and only reads the cookie; every adapter route verifies its signature and
 * derives the student from it (src/server/backend/session.ts).
 */
const COOKIE = "compass_session";

function read(value: string | undefined): { email?: string; studentId?: string } | null {
  try {
    return value ? JSON.parse(atob(value.split(".")[0].replace(/-/g, "+").replace(/_/g, "/"))) : null;
  } catch {
    return null;
  }
}

export function proxy(request: NextRequest) {
  const session = read(request.cookies.get(COOKIE)?.value);
  const { pathname, search } = request.nextUrl;
  // The roadmap shown right after onboarding is for the student just created, so it counts as an app page.
  const onboarding = pathname !== "/onboarding/roadmap" && pathname !== "/onboarding/courses" && (pathname === "/onboarding" || pathname.startsWith("/onboarding/"));
  const go = (path: string) => NextResponse.redirect(new URL(path, request.url));

  if (!session?.email && !session?.studentId) {
    if (onboarding) return go("/signup");
    return go(`/login?next=${encodeURIComponent(pathname + search)}`);
  }
  // a student may open the goal screens again ("Explore goal paths"); sign-up and academic details stay closed
  const explore = /^\/onboarding\/(aim|about|goal|goal\/map)$/.test(pathname);
  if (onboarding && !explore && session.studentId) return go("/dashboard");
  if (!onboarding && !session.studentId) return go("/onboarding");
  return NextResponse.next();
}

export const config = {
  matcher: ["/onboarding/:path*", "/dashboard/:path*", "/goals/:path*", "/roadmap/:path*", "/timeline/:path*", "/schedule/:path*", "/workbook/:path*",
    "/progress/:path*", "/course/:path*", "/quiz/:path*", "/profile/:path*", "/settings/:path*"],
};
