"use client";

import { useCallback } from "react";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { notify } from "@/components/ui/toast";
import type { Material } from "@/app/api/timeline/materials/route";

const FORMATS: Record<string, string> = { VIDEO: "Video", ARTICLE: "Reading", READING: "Reading", PRACTICE: "Practice", LECTURE: "Video" };
const line = (m: Material) => `${FORMATS[m.format] ?? m.format} · ${m.minutes} min`;

/** A study block's material for its topic, best first for this student's format preference, and a way to use another. */
export function MaterialPicker({ topicId }: { topicId: string }) {
  const list = useApi<{ current: Material | null; alternatives: Material[] }>(`/api/timeline/materials?topic=${encodeURIComponent(topicId)}`);
  const use = useCallback(async (to: string) => {
    try {
      await api("/api/timeline/materials", { method: "POST", body: JSON.stringify({ topic: topicId, to }) });
      list.retry();
    } catch (e) {
      notify(e instanceof ApiError && e.detail ? e.detail : "Couldn’t change the material.");
    }
  }, [topicId, list]);
  const { current, alternatives } = list.data ?? { current: null, alternatives: [] };
  if (!current) return null;
  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-sm font-bold text-ink">Study material</h3>
      <p className="flex items-center gap-2.5 rounded-[10px] border border-line bg-fill px-3 py-2.5 text-sm">
        <span className="min-w-0 flex-1 truncate font-semibold">{current.title}</span>
        <span className="shrink-0 text-xs text-muted">{line(current)}</span>
      </p>
      {alternatives.length > 0 && (
        <ul className="flex flex-col gap-1.5" aria-label="Other material for this topic">
          {alternatives.map((m) => (
            <li key={m.ref_id} className="flex items-center gap-2.5 rounded-[10px] border border-line px-3 py-2 text-sm">
              <span className="min-w-0 flex-1 truncate">{m.title}</span>
              <span className="shrink-0 text-xs text-muted">{line(m)}</span>
              <Button type="button" size="sm" variant="secondary" onClick={() => void use(m.ref_id)}>Use this</Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
