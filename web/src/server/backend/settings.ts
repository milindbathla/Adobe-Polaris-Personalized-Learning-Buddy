/**
 * The web adapter's tunables, from the `web:` section of the repository's config/thresholds.yaml (CLAUDE.md: tunables
 * live in config, not inline). Server-only; read once per process. A missing file or key falls back to the defaults
 * below, so the app still starts. BUDDY_THRESHOLDS_PATH overrides the file location.
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { load } from "js-yaml";

export interface WebSettings {
  cache: { ttlMs: number };
  topicsMastered: { minAnswers: number; minShare: number; itemCap: number };
}

const DEFAULTS: WebSettings = {
  cache: { ttlMs: 30_000 },
  topicsMastered: { minAnswers: 2, minShare: 0.7, itemCap: 150 },
};

let loaded: WebSettings | null = null;

const num = (v: unknown, fallback: number) => (typeof v === "number" && Number.isFinite(v) ? v : fallback);

export function webSettings(): WebSettings {
  if (loaded) return loaded;
  let web: Record<string, Record<string, unknown>> = {};
  try {
    const file = process.env.BUDDY_THRESHOLDS_PATH ?? path.resolve(process.cwd(), "..", "config", "thresholds.yaml");
    web = ((load(readFileSync(file, "utf8")) as { web?: typeof web } | null)?.web) ?? {};
  } catch {
    // no config file next to the app: the defaults stand
  }
  const tm = web.topics_mastered ?? {};
  loaded = {
    cache: { ttlMs: num(web.cache?.ttl_ms, DEFAULTS.cache.ttlMs) },
    topicsMastered: {
      minAnswers: num(tm.min_answers, DEFAULTS.topicsMastered.minAnswers),
      minShare: num(tm.min_share, DEFAULTS.topicsMastered.minShare),
      itemCap: num(tm.item_cap, DEFAULTS.topicsMastered.itemCap),
    },
  };
  return loaded;
}
