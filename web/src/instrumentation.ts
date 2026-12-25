/** Next.js runs register() once when the server starts: the DEMO_TODAY clock override (src/lib/demo-clock.ts). */
export async function register() {
  if (process.env.NEXT_RUNTIME !== "nodejs") return;
  const { PATCH, demoOffsetDays } = await import("@/lib/demo-clock");
  const days = demoOffsetDays();
  if (days) {
    new Function(`${PATCH}(${days})`)();
    console.warn(`DEMO_TODAY: the clock is moved ${days} days (today is ${new Date().toDateString()})`);
  }
}
