"""Builds the run's reports from its own files (so ``simulation.inspect`` can rebuild them for an interrupted run).

reports/execution_report.md   what ran, in order, with counts and durations
errors/fixed_errors.md, errors/unresolved_errors.md, reports/required_fixes.md
reports/final_report.md       the 14 sections of the brief, from the data; reports/analysis.md (if present) is
                              appended as the analyst's assessment
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any


def _jsonl(p: Path) -> list[dict[str, Any]]:
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            out.append({"_unparsed": line[:200]})
    return out


def _json(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _md_table(rows: list[list[Any]], head: list[str]) -> str:
    def cell(x: Any) -> str:
        return str(x if x is not None else "").replace("|", "\\|").replace("\n", " ")[:400]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(cell(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def apply_fix_log(run: Path) -> None:
    """Enter the code fixes into the registry once, with their verification status from this run's checks."""
    from .fix_log import FIXES
    errs = _jsonl(run / "errors" / "errors.jsonl")
    if any(e.get("operation") == "fix_log" for e in errs):
        return
    checks = {c["check"]: c["ok"] for c in _jsonl(run / "checks.jsonl") if "check" in c}
    n = len(errs)
    with open(run / "errors" / "errors.jsonl", "a", encoding="utf-8") as fh:
        for f in FIXES:
            n += 1
            ok = checks.get(f["verified_by_check"])
            how = f"run check '{f['verified_by_check']}' = {ok}"
            if f.get("verify") == "past_ungraded_completed":
                ok, how = _verify_past_ungraded(run)
            elif str(f.get("verify", "")).startswith("call_ok:"):
                call = f["verify"].split(":", 1)[1]
                rows = [x for x in _jsonl(run / "llm_interactions.jsonl") if x.get("call") == call]
                ok = (not any(x.get("status") == "error" for x in rows)) if rows else None
                how = (f"this run's llm_interactions.jsonl: {call} {sum(x.get('status') == 'ok' for x in rows)} ok, "
                       f"{sum(x.get('status') == 'error' for x in rows)} errors")
            elif f.get("verify") == "llm_ok":
                rows = [x for x in _jsonl(run / "llm_interactions.jsonl") if x.get("call") not in ("embed",
                                                                                                   "preflight.ping")]
                bad = [x for x in rows if x.get("status") == "error" and ("tenacity" in (x.get("error") or "")
                                                                          or "402" in (x.get("error") or ""))]
                ok = bool(rows) and not bad and sum(x.get("status") == "ok" for x in rows) > 0
                if not rows:
                    ok = None
                how = (f"this run's llm_interactions.jsonl: {sum(x.get('status') == 'ok' for x in rows)} ok, "
                       f"{sum(x.get('status') == 'error' for x in rows)} errors, {len(bad)} of them 402 / tenacity")
            fh.write(json.dumps({
                "error_id": f"ERR-{n:03d}", "operation": "fix_log", "phase": "pre-run inspection",
                "component": f["component"], "category": f["category"], "message": f["message"],
                "exception_type": None, "stack_trace": None, "trigger": f["evidence"], "root_cause": f["root_cause"],
                "severity": f["severity"], "pre_existing": f["pre_existing"], "fixed": bool(ok),
                "fix_applied": f["fix_applied"], "files_modified": f["files"],
                "validation": f"{how}; tests: {f['tests']}",
                "status": "Fixed" if ok else ("Fix applied, not verified" if ok is None else "Partially fixed"),
                "fix_required": "", "remaining_limitations": ""}) + "\n")


def _verify_past_ungraded(run: Path) -> tuple[bool | None, str]:
    """The persisted S1 profile: every semester 1-4 course completed (catalogue spelling may add a section letter,
    which onboarding records as sheet_code), and no current course from a past term."""
    import re

    from .profile_s1 import BSBE_TEMPLATE
    prof = (_json(run / "onboarding" / "onboarding_profile.json") or {}).get("profile")
    if not prof:
        return None, "no persisted profile in this run"
    norm = lambda c: re.sub(r"[A-Z]$", "", c) if re.match(r"^[A-Z]+\d+[A-Z]$", c) else c  # noqa: E731
    done = {norm(c["code"]) for c in prof.get("completed_courses") or []}
    want = {c for s in (1, 2, 3, 4) for c in BSBE_TEMPLATE[s]}
    cur = {norm(c) for c in prof.get("current_courses") or []}
    ok = want <= done and not (cur & want)
    return ok, (f"persisted profile (onboarding_profile.json): {len(want & done)}/{len(want)} sem 1-4 courses "
                f"completed (section letters normalised), past-term courses among current: {sorted(cur & want)}")


def build_reports(run: Path) -> None:
    run = Path(run)
    apply_fix_log(run)
    meta = _json(run / "metadata.json") or {}
    phases = _jsonl(run / "phases.jsonl")
    checks = [c for c in _jsonl(run / "checks.jsonl") if "check" in c]
    errs = _jsonl(run / "errors" / "errors.jsonl")
    llm = _jsonl(run / "llm_interactions.jsonl")
    sql = _jsonl(run / "supabase_queries.jsonl")
    writes = _jsonl(run / "database_changes.jsonl")
    tools = _jsonl(run / "tool_calls.jsonl")
    trace = _jsonl(run / "execution_trace.jsonl")
    turns = _jsonl(run / "conversation" / "turns.jsonl")
    kbw = _jsonl(run / "errors" / "kb_write_violations.jsonl")
    audit = _json(run / "reports" / "assessment_verification.json") or {}
    val = _json(run / "onboarding" / "onboarding_validation.json") or {}
    fails = _json(run / "onboarding" / "failure_cases.json") or []
    scen = _json(run / "roadmaps" / "replanning_scenarios.json") or []

    # ------------------------------------------------------------------ error files
    fixed = [e for e in errs if e.get("status") == "Fixed"]
    partial = [e for e in errs if e.get("status") in ("Partially fixed", "Fix applied, not verified")]
    open_ = [e for e in errs if e.get("status") not in ("Fixed", "Partially fixed", "Fix applied, not verified")]

    def err_block(e: dict[str, Any]) -> str:
        rows = [["Error ID", e.get("error_id")], ["Component", e.get("component")],
                ["Category", e.get("category")], ["Phase / step", f"{e.get('phase')} / {e.get('simulation_step')}"],
                ["Error", e.get("message")], ["Exception", e.get("exception_type")],
                ["Trigger", json.dumps(e.get("trigger"), default=str)[:400] if e.get("trigger") else ""],
                ["Root cause", e.get("root_cause")], ["Severity", e.get("severity")],
                ["Pre-existing", e.get("pre_existing")], ["Fix required", e.get("fix_required")],
                ["Fix applied", e.get("fix_applied")], ["Files affected", ", ".join(e.get("files_modified") or [])],
                ["Validation", e.get("validation")], ["Status", e.get("status")],
                ["Remaining limitations", e.get("remaining_limitations")]]
        st = ("\n<details><summary>stack trace</summary>\n\n```\n" + e["stack_trace"][-2500:] + "\n```\n</details>\n"
              if e.get("stack_trace") else "")
        return f"### {e.get('error_id')}: {str(e.get('message'))[:120]}\n\n" + _md_table(rows, ["Field", "Details"]) + "\n" + st

    (run / "errors" / "fixed_errors.md").write_text(
        "# Errors fixed (verified by this run)\n\n" + ("\n".join(err_block(e) for e in fixed) or "_none_\n")
        + "\n# Errors partially fixed / fix not verified\n\n" + ("\n".join(err_block(e) for e in partial) or "_none_\n"),
        encoding="utf-8")
    (run / "errors" / "unresolved_errors.md").write_text(
        "# Unresolved errors\n\nEvery error the run met and did not fix, including ones a retry or fallback "
        "recovered from.\n\n" + ("\n".join(err_block(e) for e in open_) or "_none_\n"), encoding="utf-8")

    # ------------------------------------------------------------------ execution report
    by_agent = Counter(t.get("agent") for t in trace)
    by_status = Counter(t.get("status") for t in trace)
    llm_ok = [x for x in llm if x.get("status") == "ok" and x.get("call") != "embed"]
    llm_err = [x for x in llm if x.get("status") == "error"]
    tok_in = sum(x.get("prompt_tokens") or 0 for x in llm_ok)
    tok_out = sum(x.get("completion_tokens") or 0 for x in llm_ok)
    lat = sorted(x.get("ms") or 0 for x in llm_ok)
    p50 = lat[len(lat) // 2] if lat else None
    p95 = lat[int(len(lat) * 0.95)] if lat else None
    sql_kind = Counter(q.get("kind") for q in sql)
    sql_err = [q for q in sql if q.get("status") == "error"]
    tables = Counter(t for q in sql for t in q.get("tables") or [])
    wtables = Counter(t for q in writes for t in q.get("tables") or [])
    tool_ok = Counter(t.get("tool") for t in tools if t.get("ok"))
    tool_bad = Counter(f"{t.get('tool')}:{t.get('error')}" for t in tools if not t.get("ok"))
    ex = ["# Execution report", "", f"Simulation `{meta.get('simulation_id')}` - status **{meta.get('status')}** - "
          f"{meta.get('started_at')} -> {meta.get('ended_at')}", "", "## Phases", "",
          _md_table([[p.get("phase"), p.get("status"), p.get("s"), p.get("error_id")] for p in phases],
                    ["Phase", "Status", "Seconds", "Error"]), "",
          "## Counts", "",
          _md_table([["execution steps (trace rows)", len(trace)], ["trace rows by status", dict(by_status)],
                     ["trace rows by agent", dict(by_agent)],
                     ["LLM calls (ok / error)", f"{len(llm_ok)} / {len(llm_err)}"],
                     ["LLM tokens in / out", f"{tok_in} / {tok_out}"], ["LLM latency p50 / p95 ms", f"{p50} / {p95}"],
                     ["SQL statements", len(sql)], ["SQL by kind", dict(sql_kind)], ["SQL errors", len(sql_err)],
                     ["database writes", len(writes)], ["writes by table", dict(wtables.most_common(25))],
                     ["writes to kb.* (violations)", len(kbw)], ["gateway tool calls", len(tools)],
                     ["tool calls failed", dict(tool_bad)], ["conversation turns", len(turns)],
                     ["checks passed / failed", f"{sum(c['ok'] for c in checks)} / {sum(not c['ok'] for c in checks)}"],
                     ["errors registered", len(errs)]], ["Metric", "Value"]), "",
          "## Checks", "", _md_table([[c.get("phase"), "PASS" if c["ok"] else "FAIL", c["check"],
                                       c.get("error_id") or "", json.dumps(c.get("detail"), default=str)[:240]]
                                      for c in checks], ["Phase", "Result", "Check", "Error", "Detail"]), "",
          "## Most-read tables", "", _md_table([[t, n] for t, n in tables.most_common(30)], ["Table", "Statements"]),
          "", "## Tool calls (ok)", "", _md_table([[t, n] for t, n in tool_ok.most_common(40)], ["Tool", "Calls"])]
    (run / "reports" / "execution_report.md").write_text("\n".join(ex) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ required fixes
    rf = ["# Required fixes (from the error registry)", "",
          _md_table([[e.get("error_id"), e.get("severity"), e.get("component"), str(e.get("message"))[:200],
                      e.get("fix_required")] for e in sorted(open_ + partial, key=lambda e: {"high": 0, "medium": 1,
                                                                                            "low": 2}.get(e.get("severity"), 3))],
                    ["Error", "Severity", "Component", "Problem", "Fix required"])]
    (run / "reports" / "required_fixes.md").write_text("\n".join(rf) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ final report (data sections)
    reco = {t: _json(run / "recommendations" / f"{t}.json") or {} for t in ("sde", "game_development", "video_editing")}
    comb = _json(run / "recommendations" / "combined_plan.json") or {}
    roads = {k: _json(run / "roadmaps" / f) or {} for k, f in (("sde", "sde_roadmap.json"),
                                                               ("game", "game_design_8_months.json"),
                                                               ("video", "video_editing_8_weeks.json"))}
    alloc = _json(run / "roadmaps" / "weekly_allocation.json") or {}
    cal0 = _json(run / "calendar" / "initial_schedule.json") or {}
    cal1 = _json(run / "calendar" / "updated_schedule.json") or {}
    pre = next((t.get("output") for t in trace if t.get("operation") == "connect+schema" and t.get("status") == "ok"), {}) or {}
    retr = {t: _json(run / "retrieval" / f"{t}.json") or {} for t in ("sde", "game", "video")}

    fr = [f"# Final report: simulation {meta.get('simulation_id')}", "",
          "## 1. Executive summary", "",
          _md_table([["Simulation ID", meta.get("simulation_id")], ["Status", meta.get("status")],
                     ["Start", meta.get("started_at")], ["End", meta.get("ended_at")],
                     ["Simulated clock", f"{meta.get('sim_clock_start', '')} -> {meta.get('sim_clock_end')}"],
                     ["LLM", meta.get("llm_model")],
                     ["Checks", f"{sum(c['ok'] for c in checks)} passed, {sum(not c['ok'] for c in checks)} failed"],
                     ["Errors", f"{len(errs)} registered: {len(fixed)} fixed, {len(partial)} partial, {len(open_)} unresolved"]],
                    ["Item", "Value"]), "",
          "## 2. Student understanding (onboarding readback)", "",
          _md_table([[k, v] for k, v in val.items() if k != "mastery_entries"], ["Validation", "Result / stored"]), "",
          "Onboarding failure cases:", "",
          _md_table([[f.get("case"), f.get("expected"), f.get("outcome"), json.dumps(f.get("detail"), default=str)[:300]]
                     for f in fails], ["Case", "Expected", "Outcome", "Detail"]), "",
          "## 3. Supabase knowledge base", "",
          _md_table([["connection", f"user {pre.get('user')}, {pre.get('server')}"],
                     ["extensions", pre.get("extensions")], ["missing tables", pre.get("missing_tables")],
                     ["row counts", pre.get("row_counts")], ["embeddings", pre.get("embeddings")],
                     ["SQL statements", len(sql)], ["SQL errors", len(sql_err)], ["writes", len(writes)],
                     ["writes to kb.*", len(kbw)]], ["Item", "Value"]), ""]
    for t, r in retr.items():
        sq = r.get("sql") or {}
        fr += [f"**Track {t}**: " + ", ".join(f"{k} {v.get('rows')} rows ({v.get('ms')} ms, via {v.get('via')})"
                                              for k, v in sq.items()),
               "", "Chat retrieval: " + "; ".join(f"'{x['query']}' -> {len(x.get('cards') or [])} cards"
                                                  + (f" ({x.get('empty_reason')})" if x.get("empty_reason") else "")
                                                  for x in r.get("chat_retrieval") or []), ""]
    fr += ["## 4. LLM (LiteLLM) analysis", "",
           _md_table([["model", meta.get("llm_model")], ["calls ok / error", f"{len(llm_ok)} / {len(llm_err)}"],
                      ["tokens in / out", f"{tok_in} / {tok_out}"], ["latency p50 / p95 (ms)", f"{p50} / {p95}"],
                      ["calls by type", dict(Counter(x.get("call") for x in llm_ok))],
                      ["errors", [x.get("error", "")[:160] for x in llm_err][:8]]], ["Item", "Value"]), "",
           "## 5. Personalized recommendations", ""]
    for t, r in reco.items():
        rows = r.get("recommendations") or []
        fr += [f"### {t} ({len(rows)} items)", "",
               _md_table([[x.get("kind"), x.get("resource_id"), x.get("title"), x.get("source"), x.get("goal"),
                           x.get("priority_rank"), x.get("estimated_minutes") or x.get("credits"),
                           x.get("explanation"), x.get("math_excluded_reason")] for x in rows[:40]],
                         ["Kind", "ID", "Title", "Source", "Goal", "Priority", "Min/credits", "Why", "Maths?"])
               if rows else "_The recommender produced no item for this track._", ""]
    fr += [f"Combined plan v{comb.get('plan_version')}: budget {comb.get('budget_minutes')}, "
           f"{comb.get('other_track_rows')} rows outside the three tracks, duplicates {comb.get('duplicates')}, "
           f"maths violations {len(comb.get('math_violations') or [])}.", "",
           "## 6. Learning roadmaps (derived view)", ""]
    for k, r in roads.items():
        ms = r.get("milestones") or []
        fr += [f"### {r.get('label')} - deadline {r.get('deadline')}; hours needed ~{r.get('hours_needed_estimate')} "
               f"vs available {r.get('hours_available')} -> feasible: {r.get('feasible_in_horizon')}", "",
               _md_table([[m.get("skill"), m.get("essential"), m.get("level_now"), m.get("level_target"),
                           m.get("estimated_hours"), m.get("due_date"), m.get("resource_status"),
                           ", ".join(x.get("title") or x["id"] for x in m.get("supabase_resources") or [])]
                          for m in ms], ["Skill", "Essential", "Now", "Target", "Hours", "Due", "Resources?",
                                         "Supabase resources"]) if ms else "_no gap skills for this track_",
               f"\nExcluded maths skills: {r.get('excluded_math_skills')}. {r.get('label_note')}", ""]
    fr += ["Weekly allocation (first 12 weeks):", "",
           _md_table([[w["week"], w["week_start"], w["sde_h"], w["editing_h"], w["game_h"], w["total_h"]]
                      for w in (alloc.get("weeks") or [])[:12]], ["Week", "Start", "SDE h", "Editing h", "Game h", "Total h"]),
           "", "## 7. Calendar", ""]
    for name, c in (("initial", cal0), ("final", cal1)):
        v = c.get("validation") or {}
        fr += [f"**{name}**: {v.get('n_blocks')} study blocks; overlaps {len(v.get('overlaps') or [])}; academic "
               f"clashes {len(v.get('academic_clashes') or [])}; limit violations {v.get('limit_violations')}; "
               f"minutes per week {v.get('minutes_per_week')}", ""]
        for day, bl in list((c.get("daily_schedule") or {}).items())[:14]:
            fr.append(f"- {day}: " + "; ".join(f"{b['start']}-{b['end']} {b['title']}" for b in bl))
        fr.append("")
    fr += ["## 8. Agent execution", "", _md_table([[a, n] for a, n in by_agent.most_common()], ["Agent", "Trace rows"]),
           "", f"Tool calls: {len(tools)} ({sum(1 for t in tools if t.get('ok'))} ok); failed: {dict(tool_bad)}", "",
           "## 9. Dynamic replanning", ""]
    for x in scen:
        fr += [f"### Scenario {x.get('scenario')}: {x.get('title')}", "", f"- input: {x.get('input')}",
               f"- reply: {x.get('reply')}", f"- changed: {x.get('changed')}",
               f"- tool calls {x['triggered']['tool_calls']}, db statements {x['triggered']['db_queries']}",
               f"- plan before: v{(x.get('before') or {}).get('plan', {}).get('version')} -> after: "
               f"v{(x.get('after') or {}).get('plan', {}).get('version')}",
               f"- preferences hours before/after: {((x.get('before') or {}).get('preferences') or {}).get('hours_per_week')}"
               f" -> {((x.get('after') or {}).get('preferences') or {}).get('hours_per_week')}", ""]
    fr += ["## 10. Error and fix report", "",
           _md_table([["total errors", len(errs)], ["fixed (verified)", len(fixed)], ["partially fixed", len(partial)],
                      ["unresolved", len(open_)], ["pre-existing", sum(1 for e in errs if e.get("pre_existing"))],
                      ["introduced during this task", sum(1 for e in errs if e.get("pre_existing") is False)],
                      ["by category", dict(Counter(e.get("category") for e in errs))]], ["Item", "Value"]), "",
           "Details: errors/fixed_errors.md, errors/unresolved_errors.md, reports/required_fixes.md.", "",
           "## 11. Assessment Engine verification", "",
           _md_table([[k, json.dumps(v, default=str)[:300]] for k, v in audit.items()], ["Item", "Value"]), "",
           "## 12. Complete execution audit", "",
           _md_table([["execution steps", len(trace)], ["LLM calls", len(llm_ok) + len(llm_err)],
                      ["Supabase statements", len(sql)], ["agent trace rows", dict(by_agent)],
                      ["tool calls", len(tools)], ["database mutations", len(writes)], ["errors", len(errs)],
                      ["logs", "execution_trace.jsonl, llm_interactions.jsonl, supabase_queries.jsonl, tool_calls.jsonl, "
                               "database_changes.jsonl, assessment_audit.jsonl, errors/errors.jsonl, agent_logs/, "
                               "state_snapshots/, conversation/, onboarding/"]], ["Item", "Value"]), ""]
    ana = run / "reports" / "analysis.md"
    if ana.exists():
        fr += ["", ana.read_text(encoding="utf-8")]
    else:
        fr += ["## 13-14. Readiness and next steps", "", "_See reports/analysis.md (written after reviewing this run)._"]
    (run / "reports" / "final_report.md").write_text("\n".join(fr) + "\n", encoding="utf-8")
