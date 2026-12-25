"""python -m simulation.inspect --run-id SIM_ID [--rebuild] [--errors] [--trace N] [--phase NAME]

Summarises a run (also an interrupted one: every log is append-only and flushed as written). --rebuild regenerates
the reports from the logs."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _rows(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="simulation.inspect")
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--errors", action="store_true", help="list every registered error")
    ap.add_argument("--trace", type=int, default=0, help="print the last N trace rows")
    ap.add_argument("--phase", help="only rows of this phase")
    a = ap.parse_args(argv)
    run = ROOT / "simulation_runs" / a.run_id
    if not run.exists():
        print(f"no run {a.run_id} under {run.parent}")
        return 1
    if a.rebuild:
        from .report import build_reports
        build_reports(run)
        print("reports rebuilt")
    meta = json.loads((run / "metadata.json").read_text(encoding="utf-8"))
    print(json.dumps(meta, indent=1)[:1500])
    phases = _rows(run / "phases.jsonl")
    print("\nphases:", ", ".join(f"{p['phase']}={p['status']}({p.get('s')}s)" for p in phases))
    checks = [c for c in _rows(run / "checks.jsonl") if "check" in c]
    print(f"checks: {sum(c['ok'] for c in checks)} pass / {sum(not c['ok'] for c in checks)} fail")
    for c in checks:
        if not c["ok"] and (not a.phase or c.get("phase") == a.phase):
            print(f"  FAIL [{c.get('phase')}] {c['check']} {c.get('error_id') or ''}")
    errs = _rows(run / "errors" / "errors.jsonl")
    print(f"errors: {len(errs)} {dict(Counter(e.get('status') for e in errs))}")
    if a.errors:
        for e in errs:
            print(f"  {e['error_id']} [{e.get('status')}/{e.get('severity')}] {e.get('component')}: "
                  f"{str(e.get('message'))[:160]}")
    for name in ("llm_interactions.jsonl", "supabase_queries.jsonl", "database_changes.jsonl", "tool_calls.jsonl",
                 "assessment_audit.jsonl", "execution_trace.jsonl"):
        print(f"{name}: {len(_rows(run / name))} rows")
    if a.trace:
        rows = [r for r in _rows(run / "execution_trace.jsonl") if not a.phase or r.get("phase") == a.phase]
        for r in rows[-a.trace:]:
            print(f"  #{r['step']} {r['timestamp']} [{r['agent']}/{r['component']}] {r['operation']} "
                  f"{r['status']} {r.get('duration_ms') or ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
