// Talking to the running app through its gateway.

/** Why the app kept the old plan after running the planner, or "" when the new one was accepted. */
export function planProblem(result) {
  const plan = result?.replan ?? result;
  if (plan?.committed !== false) return "";
  const problems = plan.validation ?? [];
  return `${problems[0]?.message ?? "it did not pass the app's checks"}${problems.length > 1 ? ` (and ${problems.length - 1} more)` : ""}`;
}

/** Runs one app function. Returns its answer; throws with the app's own message when it refuses. */
export async function callApp(tool, args) {
  const key = process.env.AGENT_API_KEY;
  if (!key) throw new Error("AGENT_API_KEY is not set, so the app cannot be called");
  const base = process.env.GATEWAY_URL || "http://127.0.0.1:8100";
  let response;
  try {
    response = await fetch(`${base}/api/agent/execute`, { method: "POST", signal: AbortSignal.timeout(120000),
      headers: { "content-type": "application/json", "x-api-key": key, "x-agent-name": "db-viewer" },
      body: JSON.stringify({ tool, arguments: args }) });
  } catch (error) {
    const failure = new Error(`The app's gateway did not answer at ${base} (${error.name}). Start it and try again.`);
    failure.unreachable = true;
    throw failure;
  }
  const reply = await response.json().catch(() => ({}));
  if (!response.ok || reply.ok !== true) throw new Error([reply.error, reply.message].filter(Boolean).join(": ") || `Gateway error ${response.status}`);
  return reply.result;
}
