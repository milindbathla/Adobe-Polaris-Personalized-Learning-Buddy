"""python -m onboarding index | status | match "<text>" | chat [--student S1024] | serve [--port 8310]

No sub-command calls a model or the network: `index` builds kb.concept / kb.concept_neighbor from vectors already
stored in Postgres; the rest run on Postgres alone."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional


def _url() -> str:
    from backend.app.db.database import database_url
    return database_url()


def _print_block(title: str, data) -> None:
    """Everything, never cut: a cut preview looked like a parsing failure and hid rows from review (ONB-01)."""
    print(f"  --- {title} ---")
    for line in json.dumps(data, default=str, indent=2, ensure_ascii=False).splitlines():
        print("  " + line)


def _print_report(rep: dict) -> None:
    """The starting report the student approves (ONB-04): the parts a student can check, each one labelled."""
    g = rep.get("goal") or {}
    prof = rep.get("profile") or {}
    unknown = "not known"
    print("  --- starting report (preview: nothing is saved until you choose 'Build my plan') ---")
    print(f"  Main goal: {g.get('resolved_name') or unknown} ({g.get('resolution_status')})")
    if g.get("secondary"):
        print(f"  Second goal: {g['secondary'].get('name')} (saved for planning, not assessed)")
    print(f"  Target: {g.get('target_window') or unknown}; commitment: {g.get('commitment') or unknown}")
    print(f"  Programme: {prof.get('programme_id') or prof.get('programme_custom') or unknown}; "
          f"year {prof.get('current_year') or unknown}; term {prof.get('current_term') or unknown}; "
          f"CPI {prof.get('cpi') if prof.get('cpi') is not None else unknown}")
    led = rep.get("academic_ledger") or []
    print(f"  Courses ({len(led)}):")
    for r in led:
        print(f"    {r.get('code')} {r.get('title') or ''} grade {r.get('grade') or '-'} "
              f"term {r.get('term') or '-'} [{r.get('status')}]{' (typed)' if r.get('typed') else ''}")
    c = rep.get("constraints_and_preferences") or {}
    print(f"  Hours a week: {c.get('hours_per_week', unknown)}; preferred credit cap: "
          f"{c.get('credit_cap_preferred', unknown)}; unavailable: {c.get('blackouts_text') or 'none given'}")
    for p in rep.get("top_priorities") or []:
        print(f"  Priority: {p.get('reason')}")
    d = rep.get("diagnostic") or {}
    print(f"  Diagnostic: {d.get('status')}" + (f" ({len(d.get('attempts') or [])} answered)"
                                                if d.get("attempts") else ""))
    r = rep.get("readiness") or {}
    print(f"  Readiness: {r.get('status')}; supported attainment {r.get('supported_attainment')}")
    for title, key in (("Missing", "missing_inputs"), ("Assumptions and conflicts", "assumptions_and_conflicts"),
                       ("Before relying on this", "handoff_conditions"), ("Limits", "limitations")):
        for x in rep.get(key) or []:
            print(f"  {title}: {x}")


def _print_question(view) -> None:
    q = view.question
    if view.notice:
        print(f"  ({view.notice})")
    print(f"\n[{view.step}] {q.prompt}")
    if q.context.get("extraction"):
        _print_block("what I read", q.context["extraction"])
    if q.context.get("report"):
        _print_report(q.context["report"])
    if q.context.get("note"):
        print(f"  note: {q.context['note']}")
    for i, o in enumerate(q.options, 1):
        mark = "*" if o.preselected else " "
        extra = ""
        if o.detail.get("advantages") is not None:
            extra = "\n       + " + "\n       + ".join(x["text"] for x in o.detail["advantages"]) if o.detail["advantages"] else ""
            extra += ("\n       - " + "\n       - ".join(x["text"] for x in o.detail["disadvantages"])
                      if o.detail.get("disadvantages") else "")
        if o.detail.get("note"):  # e.g. "no validated questions yet" on the diagnostic offer (ONB-03)
            extra += f"\n       note: {o.detail['note']}"
        print(f"  {i:>2}.{mark} {o.label}{extra}")
    extras = [(f, lab) for f, lab in (("o", "Other (type it)"), ("n", "None"), ("?", "Not sure"), ("s", "Skip"))
              if getattr(q, {"o": "allow_other", "n": "allow_none", "?": "allow_not_sure", "s": "allow_skip"}[f])]
    if extras:
        print("     " + "   ".join(f"{f}) {lab}" for f, lab in extras))


def _read_lines(prompt: str) -> str:
    print(f"  {prompt} (finish with an empty line):")
    lines = []
    while True:
        ln = input("  | ").rstrip()
        if not ln:
            return "\n".join(lines)
        lines.append(ln)


def parse_choice(q, raw: str):
    """Turn a typed reply into an AnswerIn, or raise AnswerError. Numbers may be separated by commas or spaces
    (ONB-06); every token must be valid, so "1,999" is refused instead of quietly becoming "1" (ONB-13).
    ``o:<text>`` (Other) takes the rest of the line, spaces included. Returns (answer, needs_other_text)."""
    import re
    from .flow import AnswerError
    from .models import NONE, NOT_SURE, OTHER, SKIP, AnswerIn
    special = {"n": NONE, "?": NOT_SURE, "s": SKIP}
    allowed = {"n": q.allow_none, "?": q.allow_not_sure, "s": q.allow_skip}
    head, other = raw, None
    m = re.search(r"(?:^|[,\s])o:", raw)
    if m:
        head, other = raw[:m.start()], raw[m.end():].strip()
        if not other:
            raise AnswerError("type your answer after o:")
    sel, ask_other = [], False
    for tok in [t for t in re.split(r"[,\s]+", head) if t]:
        if tok == "o" and q.allow_other:
            ask_other = True
        elif tok in special and allowed[tok]:
            sel.append(special[tok])
        elif tok.isdigit() and 1 <= int(tok) <= len(q.options):
            sel.append(q.options[int(tok) - 1].value)
        else:
            hint = f"1-{len(q.options)}" if q.options else "no numbered options"
            raise AnswerError(f"'{tok}' is not an option here ({hint}); nothing was recorded")
    if other is not None or ask_other:
        if not q.allow_other:
            raise AnswerError("this question has no 'Other' choice")
        sel.append(OTHER)
    if not sel:
        raise AnswerError("choose an option")
    if q.kind != "multi" and len(sel) > 1:
        raise AnswerError("choose exactly one option")
    return AnswerIn(question_id=q.id, selected=list(dict.fromkeys(sel)), other_text=other), ask_other and other is None


def _read_answer(view):
    from .flow import CORRECTABLE
    from .models import NONE, NOT_SURE, SKIP, AnswerIn
    q = view.question
    raw = input("> ").strip()
    special = {"n": NONE, "?": NOT_SURE, "s": SKIP}
    if q.kind in ("text", "number"):
        if raw in special:
            return AnswerIn(question_id=q.id, selected=[special[raw]])
        return AnswerIn(question_id=q.id, value=raw)
    if q.kind == "upload":
        return AnswerIn(question_id=q.id, selected=[SKIP]) if raw == "s" else ("upload", raw)
    a, needs_other = parse_choice(q, raw)
    if needs_other:
        a.other_text = input("  your answer: ").strip()
    if q.id == "review" and "change" in a.selected:
        return ("change", None)
    if q.id in CORRECTABLE and "fix" in a.selected and not a.other_text:
        a.other_text = _read_lines(CORRECTABLE[q.id])
    return a


def _choose_edit(svc, view):
    rows = svc.answered(view.session_id)
    print("  Which answer do you want to change?")
    for i, r in enumerate(rows, 1):
        print(f"  {i:>2}. [{r['step']}] {r['prompt'][:70]}\n        your answer: {r['answer']}")
    raw = input("  number (or Enter to go back)> ").strip()
    if not raw:
        return view
    if not raw.isdigit() or not 1 <= int(raw) <= len(rows):
        print(f"  ! choose 1-{len(rows)}")
        return view
    return svc.edit(view.session_id, rows[int(raw) - 1]["question_id"])


def chat(student: Optional[str]) -> int:
    from .flow import AnswerError
    from .service import OnboardingError, OnboardingService
    svc = OnboardingService(_url())
    view = svc.start(student_id=student)
    print(f"session {view.session_id}. Answer with option numbers (several: '1,3' or '1 3'), o:<text> for "
          "Other; for an upload type a file path or s to skip.")
    while not view.done:
        _print_question(view)
        try:
            a = _read_answer(view)
            if isinstance(a, tuple) and a[0] == "change":
                view = _choose_edit(svc, view)
            elif isinstance(a, tuple):
                p = Path(a[1].strip('"'))
                res, view = svc.upload(view.session_id, view.question.upload_kind, p.name, p.read_bytes())
                print(f"  upload: {res.status} {res.message} redacted: {res.redactions}")
            else:
                view = svc.answer(view.session_id, a)
        except (AnswerError, OnboardingError, OSError) as e:
            print(f"  ! {e}")
    print(view.notice or "done")
    _print_report(svc.report(view.session_id))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="onboarding")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index", help="rebuild kb.concept / kb.concept_neighbor from stored vectors (no model call)")
    sub.add_parser("status", help="concept index counts")
    m = sub.add_parser("match", help="run kb.concept_match on some text")
    m.add_argument("text")
    m.add_argument("--kinds", default="career,goal,track,skill")
    m.add_argument("-n", type=int, default=10)
    c = sub.add_parser("chat", help="walk through onboarding in the terminal")
    c.add_argument("--student")
    s = sub.add_parser("serve", help="HTTP API on 127.0.0.1")
    s.add_argument("--port", type=int, default=8310)  # 8300 is the voice service; both on 8300 made teach-back voice fail
    args = ap.parse_args(argv)

    if args.cmd == "index":
        from .similarity import build_index
        print(json.dumps(build_index(_url()), indent=2))
    elif args.cmd == "status":
        import psycopg
        from psycopg.rows import dict_row
        from .similarity import index_status
        with psycopg.connect(_url(), row_factory=dict_row) as conn:
            print(json.dumps(index_status(conn), indent=2))
    elif args.cmd == "match":
        import psycopg
        from psycopg.rows import dict_row
        from .similarity import match
        with psycopg.connect(_url(), row_factory=dict_row) as conn:
            for r in match(conn, args.text, args.kinds.split(","), top_n=args.n):
                via = ", ".join(f"{v['anchor_label']}" for v in (r["via"] or [])[:2])
                print(f"{r['score']:.3f}  {r['kind']:<8} {r['label']}   <- {via}")
    elif args.cmd == "chat":
        return chat(args.student)
    elif args.cmd == "serve":
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(), host="127.0.0.1", port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
