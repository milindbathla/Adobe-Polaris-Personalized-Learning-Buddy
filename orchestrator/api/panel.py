"""The "What the buddy knows" panel (main 4.11). It reads the same stores the agents read, runs no LLM, and
sends every change through the kernel as an ordinary command, so a panel edit is checked, logged and acted on
exactly like the same request typed in chat.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from orchestrator.engines.adapters import term_label
from orchestrator.contracts.schemas import PanelItem, PanelView, QuoteSpan, Reply, ResolvedCommand, TurnRequest

if TYPE_CHECKING:
    from orchestrator.kernel.orchestrator import Orchestrator


def certainty_word(c: float) -> str:
    return "sure" if c >= 0.85 else "likely" if c >= 0.6 else "maybe"


def build_panel(orc: "Orchestrator", sid: str) -> PanelView:
    kb = orc.engines.kb
    items: list[PanelItem] = []
    st = orc.engines.student(sid)
    for g in st.goals.current():
        name = kb.goals[g.profile_ref].name if g.profile_ref in kb.goals else g.profile_ref
        if g.profile_ref.startswith("custom:"):  # the student's own short-term skill goal (D129): no goal name
            name = "Short-term skill goal"
        items.append(PanelItem(ref=g.goal_id, group="GOALS", text=f"{name}" + (f", target {g.target_date}"
                                                                              if g.target_date else ""),
                               status_chip="CONFIRMED", actions=["EDIT"]))
    if st.goals.priority_stack:
        items.append(PanelItem(ref="priority_stack", group="GOALS", text="Priority order: " + ", ".join(
            s.stream.replace("_", " ").lower() for s in st.goals.priority_stack), status_chip="CONFIRMED",
                               actions=["EDIT"]))
    turns = {t["turn_id"]: t for t in orc.turns.all(sid)}
    eps = orc.episodes.all(sid)
    ep_of = {tid: e.episode_id for e in eps for tid in e.turn_ids}
    for e in orc.persona.all(sid):
        if e.status not in ("ACTIVE", "PROPOSED"):
            continue
        said = turns.get(e.provenance.turn_id or "", {}).get("at")
        base = dict(ref=e.entry_id, text=e.text, quote=e.provenance.quote, said_on=said,
                    episode_id=ep_of.get(e.provenance.turn_id or ""), certainty_word=certainty_word(e.confidence),
                    promoted_to=e.promoted_to)
        if e.status == "PROPOSED" or e.kind == "OPEN_QUESTION":
            items.append(PanelItem(group="WAITING", status_chip="WAITING", actions=["CONFIRM", "NOT_TRUE"], **base))
        elif e.kind in ("INTENT", "COMMITMENT", "SCHEDULED_INTENT"):
            acts = ["CONFIRM", "EDIT", "DELETE"] + (["APPLY"] if e.kind == "INTENT" and not e.promoted_to and
                                                    e.value.get("action") == "TAKE_COURSE" else [])
            items.append(PanelItem(group="PLANS", status_chip="CONFIRMED", actions=acts, **base))  # type: ignore
        elif e.kind in ("PREFERENCE", "CONSTRAINT"):
            items.append(PanelItem(group="PREFERENCES", status_chip="CONFIRMED", actions=["EDIT", "DELETE"], **base))
        elif e.kind == "FACT":
            items.append(PanelItem(group="PREFERENCES", status_chip="CONFIRMED", actions=["EDIT", "DELETE"], **base))
    for q in orc.state.load(sid)["questions"].values():
        if q["status"] in ("PENDING", "ASKED"):
            items.append(PanelItem(ref=q["question_id"], group="WAITING", text=q["display_text"],
                                   status_chip="WAITING", actions=["CONFIRM", "NOT_TRUE"]))
    lp = orc.state.learner(sid)
    if lp:
        fw = max(lp.format_weights, key=lambda k: lp.format_weights[k])
        items.append(PanelItem(ref="learner_profile", group="HOW_YOU_LEARN", status_chip="MEASURED",
                               text=f"You seem to gain most from {fw.lower()} material so far" +
                                    (f"; your best study times are {', '.join(lp.best_windows)}" if lp.best_windows
                                     else "") + ".", actions=["DISPUTE"]))
        for d in lp.disputes:
            items.append(PanelItem(ref=d["entry_id"], group="HOW_YOU_LEARN", status_chip="CONFIRMED",
                                   text=f"Your view: {d['text']}", actions=["DELETE"]))
    for sk, m in sorted(st.mastery.skills.items()):
        n = [ev for ev in st.mastery.evidence if ev.skill_id == sk]
        if not n and m.p_mastery == 0:
            continue
        items.append(PanelItem(ref=f"skill:{sk}", group="SHOWN", status_chip="MEASURED",
                               text=f"{kb.skills[sk].name if sk in kb.skills else sk}: mastery {m.p_mastery:.2f} from "
                                    f"{len(n)} tested result{'s' if len(n) != 1 else ''}"
                                    + (f", last on {str(n[-1].recorded_at)[:10]}" if n else ""),
                               actions=["RECHECK"]))
    on = orc.state.load(sid).get("affect_tracking", True)
    items.append(PanelItem(ref="affect_tracking", group="STEADINESS", status_chip="CONFIRMED",
                           text=f"Mood tracking is {'on' if on else 'off'}.", actions=["EDIT"]))
    for e in sorted(eps, key=lambda x: x.start, reverse=True):
        items.append(PanelItem(ref=e.episode_id, group="CONVERSATIONS", status_chip="DONE", said_on=e.start,
                               text=e.summary or "; ".join(f"{d['command']}: {d['outcome'].lower()}"
                                                           for d in e.decisions) or "A conversation",
                               episode_id=e.episode_id, actions=["OPEN", "DELETE"]))
    return PanelView(student_id=sid, items=items, affect_tracking_on=on)


def export_all(orc: "Orchestrator", sid: str) -> dict[str, Any]:
    return {"student_id": sid, "panel": build_panel(orc, sid).model_dump(),
            "persona": [e.model_dump() for e in orc.persona.all(sid)],
            "semantic": [f.model_dump(exclude={"embedding"}) for f in orc.semantic.all(sid)],
            "episodes": [e.model_dump() for e in orc.episodes.all(sid)],
            "affect_profile": orc.state.affect(sid).model_dump()}


def run_panel_action(orc: "Orchestrator", req: TurnRequest) -> Reply:
    """Panel action -> the matching kernel command (4.11 'What each action does')."""
    from orchestrator.kernel.orchestrator import Outcome

    sid, ses = req.student_id, req.session_id
    tid = req.turn_id or "t_panel"
    ma = req.memory_action
    assert ma is not None
    quote = QuoteSpan(turn_id=tid, zone="Z1", start=0, end=len(ma.new_value or ""), text=ma.new_value or "")

    def rc(command: str, args: dict[str, Any]) -> ResolvedCommand:
        return ResolvedCommand(student_id=sid, session_id=ses, turn_id=tid, command=command, args=args, source="PANEL",
                               quote=quote)

    o: Outcome
    a = ma.action
    tgt = ma.target_ref or ""
    if a == "CONFIRM":
        q = orc.state.load(sid)["questions"].get(tgt)
        if q:
            from orchestrator.contracts.schemas import FollowUpRequest
            o = orc._answer_follow_up(sid, ses, tid, FollowUpRequest.model_validate(q),
                                      (q.get("options") or ["Yes"])[0])
        else:
            o = orc.execute(rc("MEMORY.confirm", {"entry_ref": tgt}), None)
    elif a in ("DELETE", "NOT_TRUE"):
        if tgt.startswith("ep_"):
            orc.episodes.delete(sid, tgt)
            o = Outcome(command="MEMORY.forget", tier="T2", audit_outcome="APPLIED", lines=["Deleted."])
        elif tgt.startswith("sf_"):
            orc.semantic.invalidate(orc._kernel_token(sid), sid, tgt, "RETRACTED")
            o = Outcome(command="MEMORY.forget", tier="T2", audit_outcome="APPLIED", lines=["Deleted."])
        elif tgt.startswith("q_"):
            orc.budget.mark(sid, tgt, "DECLINED")
            o = Outcome(command=None, tier="T0", audit_outcome="APPLIED", lines=["Okay."])
        else:
            o = orc.execute(rc("MEMORY.forget", {"entry_ref": tgt}), None)
    elif a == "EDIT":
        if tgt == "affect_tracking":
            on = (ma.new_value or "").lower() in ("on", "true", "1", "yes")
            o = orc.execute(rc("PREF.update", {"field": "affect_tracking", "value": on}), None)
        else:
            o = orc.execute(rc("MEMORY.edit", {"entry_ref": tgt, "new_value": ma.new_value}), None)
    elif a == "TOGGLE_AFFECT":
        on = not orc.state.load(sid).get("affect_tracking", True)
        o = orc.execute(rc("PREF.update", {"field": "affect_tracking", "value": on}), None)
    elif a == "APPLY":
        e = orc.persona.get(sid, tgt)
        if e and e.value.get("action") == "TAKE_COURSE" and e.value.get("term"):
            o = orc.execute(rc("PLAN.pin_course", {"course_code": e.value["course_code"], "term": e.value["term"]}),
                            None)
        else:
            o = Outcome(lines=["There's nothing in your plan this can change yet."], audit_outcome="ANSWERED")
    elif a == "RECHECK":
        skill = tgt.split(":", 1)[-1]
        topics = [t for t, x in orc.engines.kb.topics.items() if any(s.skill_id == skill for s in x.teaches)][:1]
        date = (orc.now().date()).isoformat()
        from datetime import timedelta
        date = (orc.now().date() + timedelta(days=1)).isoformat()
        o = orc.execute(rc("ASSESS.schedule", {"topic_ids": topics, "date": date, "length_min": 15}), None)
    elif a == "DISPUTE":
        def f(d: dict[str, Any]) -> None:
            lp = d.get("learner_profile") or {}
            lp.setdefault("disputes", []).append({"entry_id": f"dispute_{len(lp.get('disputes', []))}",
                                                  "text": ma.new_value or "that's not right", "at": orc.now().isoformat()})
            d["learner_profile"] = lp
        orc.state.update(sid, f)
        o = Outcome(command="STATEMENT", tier="T2", audit_outcome="APPLIED",
                    lines=["Noted. I'll show your view next to the measured one; the measured one still guides the "
                           "plan until the evidence changes."])
    elif a == "EXPORT":
        o = Outcome(lines=[json.dumps({"export": "use GET /api/students/{id}/memory/export"})])
    elif a == "FORGET_ALL":
        if (ma.typed_confirmation or "").strip().lower() != "forget":
            o = Outcome(command="MEMORY.forget_all", tier="T4", audit_outcome="REJECTED",
                        lines=["Type \"forget\" to confirm."])
        else:
            o = orc._forget_all(sid, ses, tid)
    else:
        o = Outcome(lines=["Unknown action."])
    orc._audit(sid, tid, "PANEL", command=o.command, tier=o.tier, outcome=o.audit_outcome,  # type: ignore[arg-type]
               detail={"action": a, "target": tgt, **o.detail})
    text = " ".join(o.lines) or "Done."
    return Reply(student_id=sid, session_id=ses, turn_id=tid, text=text, cards=o.cards)


_ = term_label
