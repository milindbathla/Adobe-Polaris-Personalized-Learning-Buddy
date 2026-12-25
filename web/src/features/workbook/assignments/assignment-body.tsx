"use client";

import { History } from "lucide-react";
import { ComingSoonButton } from "@/components/ui/coming-soon";
import { useApi } from "@/hooks/use-api";
import type { Assignment, Deliverable } from "@/types/core";
import { ResourceList, SectionTitle } from "../shared/ui";
import type { AssignmentDetail } from "../types";
import { Deliverables } from "./deliverables";
import { doneCount, dueLine, statusLabel } from "./status";
import { InlineAlert } from "@/components/ui/alert";

/** What an open assignment card holds. */
export function AssignmentBody({ assignment, detail, saveFailed, weekLabel, onChange }: {
  assignment: Assignment;
  detail: AssignmentDetail & { description?: string; addedBy?: string };
  saveFailed: boolean;
  weekLabel: string;
  onChange: (deliverables: Deliverable[]) => void;
}) {
  const submitted = Boolean(assignment.submittedAt);
  const history = useApi<{ history: { at: string; by: string; what: string }[] }>(`/api/assignments/${encodeURIComponent(assignment.id)}/history`);
  const stats = [
    ["Status", statusLabel(assignment)],
    ["Weight", detail.weight],
    ["Est. time", detail.estimate],
    ["Done", `${doneCount(assignment)} of ${assignment.deliverables.length}`],
  ];
  const rows = [
    ...(submitted ? [] : [["Scheduled for", detail.scheduledFor]]),
    ["Submission", dueLine(assignment)],
    ["Format", detail.format],
    ["Pre-recs", detail.prerequisites.join(", ")],
  ];

  return (
    <div className="mt-3.5 grid grid-cols-[minmax(0,1fr)] gap-5 border-t border-[#ededed] pt-4">
      <p className="text-xs text-muted">{weekLabel}</p>
      <dl className="grid grid-cols-2 gap-2">
        {stats.map(([k, v]) => (
          <div key={k} className="rounded-xl bg-page px-3.5 py-3">
            <dt className="text-[12px] text-muted">{k}</dt>
            <dd className="text-[17px] font-bold">{v}</dd>
          </div>
        ))}
      </dl>
      <dl className="grid">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-3 border-b border-fill py-2.5 text-sm">
            <dt className="text-muted">{k}</dt>
            <dd className="text-right font-bold">{v}</dd>
          </div>
        ))}
      </dl>
      {saveFailed && <InlineAlert tone="error" title="Your last change wasn’t saved">Tick it again; the list shows what is saved.</InlineAlert>}
      {detail.description && <p className="rounded-xl bg-page p-3.5 text-sm wrap-anywhere whitespace-pre-line text-sub">{detail.description}</p>}
      {detail.addedBy && <p className="text-xs text-muted">Added by {detail.addedBy}</p>}
      <Deliverables deliverables={assignment.deliverables} onChange={onChange} />
      <section>
        <SectionTitle><span className="inline-flex items-center gap-1.5"><History className="size-3.5" />HISTORY</span></SectionTitle>
        {history.data?.history.length ? (
          <ol className="grid gap-1.5">
            {history.data.history.map((h, i) => (
              <li key={i} className="flex gap-3 text-sm"><span className="w-28 shrink-0 text-muted">{new Date(h.at).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</span><span className="text-ink">{h.what}</span><span className="ml-auto text-muted">{h.by}</span></li>
            ))}
          </ol>
        ) : <p className="text-sm text-muted">{history.error ? "History couldn’t be loaded." : history.data ? "No changes yet." : "Loading…"}</p>}
      </section>
      <section>
        <SectionTitle>SUGGESTED RESOURCES</SectionTitle>
        {detail.resources.length ? <ResourceList resources={detail.resources} /> : <p className="py-2 text-sm text-muted">No resources yet.</p>}
        <ComingSoonButton variant="secondary" size="sm">Add resource</ComingSoonButton>
      </section>
    </div>
  );
}
