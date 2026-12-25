/**
 * DEMO_TODAY: run the web app as if today were another date (same rule as the Python services' demo_clock.py).
 *
 * Set DEMO_TODAY=2027-01-05 in the repository's .env and restart the dev server. `Date.now()` and `new Date()` then
 * move by whole days to that date, on the server (src/instrumentation.ts) and in the browser (the root layout's
 * inline script), so the time of day stays real and the clock still advances. Unset, nothing is patched.
 */

/** Browser and server patch: one function body, so both run the same code. `days` is the whole-day offset. */
export const PATCH = `(function(days){try{if(!days||globalThis.__demoClock)return;var R=Date,ms=days*864e5;
function D(){var a=arguments;if(!(this instanceof D))return new R(R.now()+ms).toString();
return a.length?new (Function.prototype.bind.apply(R,[null].concat([].slice.call(a))))():new R(R.now()+ms)}
D.prototype=R.prototype;D.now=function(){return R.now()+ms};D.parse=R.parse;D.UTC=R.UTC;
Object.setPrototypeOf(D,R);globalThis.__realDate=R;globalThis.Date=D;globalThis.__demoClock=days}catch(e){}})`;

function demoToday(): string | undefined {
  if (process.env.DEMO_TODAY !== undefined) return process.env.DEMO_TODAY;
  try {
    // the repository's one .env (the Python services read the same line)
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const fs = require("node:fs") as typeof import("node:fs");
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const path = require("node:path") as typeof import("node:path");
    const text = fs.readFileSync(path.join(process.cwd(), "..", ".env"), "utf8");
    const m = text.match(/^\s*DEMO_TODAY\s*=\s*["']?(\d{4}-\d{2}-\d{2})/m);
    return m?.[1];
  } catch {
    return undefined;
  }
}

/** Whole days from the real today (local calendar) to DEMO_TODAY; 0 when unset. Server side only. */
export function demoOffsetDays(): number {
  const raw = demoToday()?.trim();
  const m = raw?.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return 0;
  const R = ((globalThis as { __realDate?: DateConstructor }).__realDate ?? Date);
  const now = new R(R.now());
  const real = new R(now.getFullYear(), now.getMonth(), now.getDate());
  const target = new R(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Math.round((target.getTime() - real.getTime()) / 864e5);
}

/** The inline browser script for the root layout ("" when there is no override). */
export function demoClockScript(days: number): string {
  return days ? `${PATCH}(${days})` : "";
}
