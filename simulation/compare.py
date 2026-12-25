"""python -m simulation.compare --run-a SIM_ID_1 --run-b SIM_ID_2

Side by side: status, check outcomes that differ, error counts by category, LLM / SQL / tool volumes, and the
final recommendations per track."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _rows(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _summary(run: Path) -> dict:
    checks = {c["check"]: c["ok"] for c in _rows(run / "checks.jsonl") if "check" in c}
    errs = _rows(run / "errors" / "errors.jsonl")
    reco = {}
    for t in ("sde", "game_development", "video_editing"):
        p = run / "recommendations" / f"{t}.json"
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        reco[t] = sorted({r.get("resource_id") for r in d.get("recommendations") or []})
    meta = json.loads((run / "metadata.json").read_text(encoding="utf-8"))
    return {"status": meta.get("status"), "model": meta.get("llm_model"), "checks": checks,
            "errors": Counter(e.get("category") for e in errs), "n_errors": len(errs),
            "llm": len(_rows(run / "llm_interactions.jsonl")), "sql": len(_rows(run / "supabase_queries.jsonl")),
            "writes": len(_rows(run / "database_changes.jsonl")), "tools": len(_rows(run / "tool_calls.jsonl")),
            "reco": reco}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="simulation.compare")
    ap.add_argument("--run-a", required=True)
    ap.add_argument("--run-b", required=True)
    a = ap.parse_args(argv)
    A, B = (_summary(ROOT / "simulation_runs" / r) for r in (a.run_a, a.run_b))
    print(f"{'':28}{a.run_a:>28}{a.run_b:>28}")
    for k in ("status", "model", "n_errors", "llm", "sql", "writes", "tools"):
        print(f"{k:28}{str(A[k]):>28}{str(B[k]):>28}")
    print("\nchecks that differ:")
    for c in sorted(set(A["checks"]) | set(B["checks"])):
        if A["checks"].get(c) != B["checks"].get(c):
            print(f"  {c[:80]:80} {A['checks'].get(c)!s:>6} {B['checks'].get(c)!s:>6}")
    print("\nerrors by category:")
    for c in sorted(set(A["errors"]) | set(B["errors"]), key=str):
        print(f"  {str(c):40} {A['errors'].get(c, 0):>5} {B['errors'].get(c, 0):>5}")
    print("\nrecommendations per track (only in A / only in B):")
    for t in A["reco"]:
        print(f"  {t}: A-only {sorted(set(A['reco'][t]) - set(B['reco'][t]))[:15]}; "
              f"B-only {sorted(set(B['reco'][t]) - set(A['reco'][t]))[:15]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
