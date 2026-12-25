"""The personalization agent's memory writer: what the student says about themselves becomes memory.

It runs after the reply is sent, never on the reply path, and changes nothing itself: every entry goes to the kernel
as a MemoryPatch. What a new fact replaces is decided here, once (mem0 reconcile and the subject key).

Per turn, three steps:
1. extract: the model reads the student's message (SP-PA-EXTRACT) and returns facts. Each fact has a kind, one plain
   sentence, the exact quote, a subject key ("club:dance", "course:esc201", "pref:hours_per_week") and how long it
   holds (TODAY ... LASTING). Code checks the quote is really in the message and drops contact details.
2. reconcile: mem0 finds the nearest stored facts. Nothing close: add. Close: the model says ADD, UPDATE, SUPERSEDE or
   NOOP (SP-PA-RECONCILE). A replaced fact is marked, never rewritten.
3. submit: the fact goes to the kernel as a persona entry (the "What the buddy knows" panel), with the entries it
   replaces. The kernel only runs code checks (quote, capability, refs, HARD rules) and applies it.

The subject key does the work the old word rules did: a newer fact on the same subject replaces the older one, a
course intent is a "course:<code>" key the catalogue knows, and a settings change retires the memory about that
setting ("pref:<field>"). The expiry class becomes a date in code.

If the model fails, nothing is learnt from that turn. There are no retry queues and no rules reading the words.

The kernel also calls fulfilment_check and learner_profile (nightly, code only) and from_onboarding (the onboarding report becomes confirmed entries).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from orchestrator.contracts.schemas import (CapabilityToken, ExtractedFact, FollowUpRequest, LearnerProfile, LLMCallLog,
                                            MemoryPatch, PersonaEntry, Provenance, ReconcileDecision, SemanticFact,
                                            UtteranceExtraction, now_iso)
from orchestrator.dialogue.guard import PII_MARKERS, z1_contains
from orchestrator.engines.adapters import KB, Engines, registration_dates
from orchestrator.llm.client import StructuredLLM
from orchestrator.personalization.memory import StudentMemory
from orchestrator.memory.stores import KIND_FAMILY, PersonaStore, PersonaWriteError, StateStore, TurnStore, parse_dt

WINDOW_OF_HOUR = [(0, 9, "early"), (9, 12, "morning"), (12, 17, "afternoon"), (17, 24, "evening")]
WINDOW_RANGE = {"early": "07:00-09:00", "morning": "09:00-12:00", "afternoon": "13:00-17:00",
                "evening": "18:00-21:00"}
MODALITY_CONFIDENCE = {"COMMITTED": 0.9, "PLANNED": 0.7, "CONSIDERING": 0.5}
SUBJECT_AREAS = ("performance", "club", "activity", "schedule", "course", "goal", "pref", "living", "other")
INJECTION_MEMORY_CUTOFF = 0.8  # the kernel's own refusal threshold: a turn it refused teaches nothing
NEAR, SAME = 0.60, 0.92  # mem0 scores: below NEAR a fact is new; at SAME with the same words it is a duplicate
# a request is kept by its own store (calendar, settings, the answer itself), so it is not copied into memory
REQUEST_COMMANDS = {"SIDE_QUESTION", "ASK_ME", "CAL.add_event", "CAL.change_event", "CAL.agenda", "PREF.update",
                    "ASSESS.now", "MEMORY.show", "MEMORY.forget", "MEMORY.forget_all", "MEMORY.edit", "MEMORY.confirm",
                    "OFF_TOPIC", "CHAT", "PLAN.pin_course", "PLAN.explain", "WHAT_IF"}


def windows_overlap(a: list[str], b: list[str]) -> bool:
    """Do two lists of "HH:MM-HH:MM" ranges overlap anywhere."""
    def rng(w: str) -> tuple[int, int]:
        x, y = w.split("@")[0].split("-")
        return int(x[:2]) * 60 + int(x[3:5]), int(y[:2]) * 60 + int(y[3:5])
    try:
        return any(rng(x)[0] < rng(y)[1] and rng(y)[0] < rng(x)[1] for x in a for y in b)
    except (ValueError, IndexError):
        return False


def window_of(dt: datetime) -> str:
    return next((n for a, b, n in WINDOW_OF_HOUR if a <= dt.hour < b), "evening")


def _rate(done: float, total: float, prior: float = 0.5, weight: float = 2.0) -> float:
    """Share done, pulled toward ``prior`` when there are few observations."""
    return (done + weight * prior) / (total + weight)


def valid_subject(key: Optional[str]) -> bool:
    """area:subject[:detail], lower case words joined by "_", area from SUBJECT_AREAS (sp-pa-extract rule 7)."""
    parts = (key or "").split(":")
    return 2 <= len(parts) <= 3 and parts[0] in SUBJECT_AREAS and \
        all(p and len(p) <= 40 and p == p.lower() and p.replace("_", "").isalnum() for p in parts[1:])


def valid_term(t: str) -> bool:
    year, _, half = t.partition("-")
    return len(year) == 4 and year.isdigit() and half in ("ODD", "EVEN")


def subject_of(e: PersonaEntry) -> Optional[str]:
    return next((r[5:] for r in (e.value or {}).get("refs") or [] if str(r).startswith("subj:")), None)


class PersonalizationAgent:
    def __init__(self, llm: StructuredLLM, engines: Engines, persona: PersonaStore, semantic: StudentMemory,
                 turns: TurnStore, state: StateStore, submit: Callable[..., Any],
                 mint: Callable[[], CapabilityToken]):
        self.llm, self.eng, self.persona, self.sem = llm, engines, persona, semantic
        self.turns, self.state = turns, state
        self.submit, self.mint = submit, mint
        self.kb: KB = engines.kb

    # ================================================== per turn
    def on_turn(self, sid: str, session_id: str, turn_id: str, z1: str, intents: list[dict[str, Any]]) -> dict[str, Any]:
        t = self.turns.get(sid, turn_id)
        if t is not None and float((t.get("risk") or {}).get("injection") or 0) >= INJECTION_MEMORY_CUTOFF:
            return {"facts": [], "patches": [], "llm_calls": [], "skipped": "INJECTION_FLAGGED"}
        # the model call runs with no student lock held, so the student's next message is not kept waiting
        ext, logs = self.extract(sid, z1)
        report: dict[str, Any] = {"facts": [], "patches": [], "llm_calls": [l.model_dump() for l in logs]}
        if ext is None:
            report["failed"] = True
            return report
        with self.turns.f.lock(sid):
            return self._apply(sid, session_id, turn_id, z1, ext, report, intents)

    def _apply(self, sid: str, session_id: str, turn_id: str, z1: str, ext: UtteranceExtraction,
               report: dict[str, Any], intents: list[dict[str, Any]]) -> dict[str, Any]:
        token = self.mint()
        cmds = {str(i.get("command")) for i in intents}
        facts = ext.facts
        if cmds and cmds <= REQUEST_COMMANDS:
            # "I failed my thermo midsem, what now?" keeps the fact; "quiz me on thermo" keeps nothing, and a turn
            # that wrote the calendar or the settings already stored what it said there
            own_store = any(c.startswith("CAL.") or c == "PREF.update" for c in cmds)
            facts = [f for f in facts if (f.kind == "FACT" and not own_store) or
                     (f.kind == "INTENT" and str(f.subject_key or "").startswith("goal:"))]
        for f in facts:
            if f.kind == "INTENT" and "REMIND.set" in cmds:
                continue  # the reminder already holds it
            span = z1_contains(z1, f.quote)
            if span is None or any(m in f.quote or m in f.text for m in PII_MARKERS):
                continue  # quotes come from the student's own words, and a removed contact detail is not a fact
            entry = self.entry_from_fact(sid, turn_id, f, z1[span[0]:span[1]])
            fact_id = self.reconcile(sid, turn_id, f, entry, token, report)
            row = report["facts"][-1] if report["facts"] else {}
            if row.get("label") in ("NOOP", "REJECTED"):
                continue  # already known, or refused by mem0 itself
            out = self.submit(MemoryPatch(student_id=sid, session_id=session_id, turn_id=turn_id, op="CREATE",
                                          entry=entry, basis=[f"turn:{turn_id}#q0"]), token, fact_id=fact_id,
                              replaces=row.get("replaces") or [])
            report["patches"].append(out)
            if out.get("outcome") == "REJECT" and fact_id:
                # the kernel refused the entry: mem0 must not keep it either, and what it replaced comes back
                kt = self.mint_kernel()
                self.sem.invalidate(kt, sid, fact_id, "RETRACTED")
                if row.get("target"):
                    self.sem.restore(kt, sid, row["target"])
        return report

    def extract(self, sid: str, z1: str) -> tuple[Optional[UtteranceExtraction], list[LLMCallLog]]:
        known = [{"kind": e.kind, "text": e.text, "subject_key": subject_of(e)} for e in self.persona.live(sid)][:20]

        def check(o: UtteranceExtraction) -> Optional[str]:
            for f in o.facts:
                if z1_contains(z1, f.quote) is None:
                    return f"quote {f.quote!r} is not in STUDENT_TEXT"
                if f.term is not None and not valid_term(f.term):
                    return f"term {f.term!r} must be YYYY-ODD or YYYY-EVEN"
                if f.subject_key is not None and not valid_subject(f.subject_key):
                    return (f"subject_key {f.subject_key!r} must be area:subject in lower case with an area from "
                            f"{', '.join(SUBJECT_AREAS)}")
            return None

        out, log = self.llm.call("pa.extract", "SP-PA-EXTRACT", {"persona_slice": known, "z1_text": z1,
                                                       "current_term": self.eng.student(sid).profile.current_term},
                                 UtteranceExtraction, check=check, budgeted=False)
        return out, [log]

    # -------------------------------------------------- a fact -> a persona entry
    def entry_from_fact(self, sid: str, turn_id: str, f: ExtractedFact, quote: str) -> PersonaEntry:
        now = self.eng.clock()
        subj = f.subject_key
        refs = [f"subj:{subj}"] if subj else []
        value: dict[str, Any] = {"text": f.text, "refs": list(refs)}
        retire: Optional[dict[str, Any]] = None
        area, _, name = (subj or "").partition(":")
        code = name.split(":")[0].upper()
        if f.kind == "INTENT" and area == "course" and code in self.kb.courses:
            # "will take ESC201 next sem": a course intent gets a registration reminder and is fulfilled once taken
            term = f.term
            refs = [f"course:{code}", *([f"term:{term}"] if term else []), *refs]
            value = {"action": "TAKE_COURSE", "course_code": code, "term": term, "refs": list(refs)}
            if term:
                close = registration_dates(term)["add_drop_close"]
                retire = {"kind": "CALENDAR_EVENT", "ref": f"ACADEMIC:add_drop_close:{term}", "at": close.isoformat()}
        elif f.kind == "INTENT" and area == "goal":
            value = {"action": "CAREER_GOAL", "text": f.text, "refs": list(refs)}
        if retire is None:
            until = self._expiry(sid, f.expires, now)
            if until is not None:  # "1 hour max tonight", "keep it light this week" expire when their time is up
                retire = {"kind": "DATE", "at": until.isoformat(), "rule": "TIME_WORDS"}
        return PersonaEntry(student_id=sid, kind=f.kind, subject_refs=refs, value=value, text=f.text[:200],
                            modality=f.modality,
                            provenance=Provenance(source="USER_UTTERANCE", turn_id=turn_id, zone="Z1", quote=quote,
                                                  quote_verified=True),
                            confidence=MODALITY_CONFIDENCE.get(f.modality, 0.5), retire_rule=retire,
                            review_at=str(retire["at"])[:10] if retire else None, valid_from=now.isoformat())

    def _expiry(self, sid: str, cls: Optional[str], now: datetime) -> Optional[date]:
        """The last day for the extractor's expiry class. The model judges the words; the date is computed here."""
        today = now.date()
        if cls in (None, "LASTING"):
            return None
        if cls == "UNTIL_EXAMS_END":
            return self._exams_end(sid, now)
        if cls == "FOR_NOW":  # "right now", "these days": reviewed after a configured stretch
            from orchestrator.kernel import tunables
            return today + timedelta(days=int(tunables.get("right_now_days", 14)))
        month_end = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return {"TODAY": today, "TOMORROW": today + timedelta(days=1),
                "THIS_WEEK": today + timedelta(days=6 - today.weekday()),
                "NEXT_WEEK": today + timedelta(days=13 - today.weekday()), "THIS_MONTH": month_end}.get(cls)

    def _exams_end(self, sid: str, now: datetime) -> date:
        """The first exam week's end on the academic calendar in the next 60 days, else three weeks out."""
        try:
            ends = [parse_dt(e["end"]).date() for e in self.eng.calendar_events(sid, now, now + timedelta(days=60))
                    if e.get("type") == "ACADEMIC" and "exam" in str(e.get("title", "")).lower()]
        except Exception:  # noqa: BLE001  no calendar
            ends = []
        return min(ends) if ends else now.date() + timedelta(days=21)

    # -------------------------------------------------- compare with what mem0 already holds
    def reconcile(self, sid: str, turn_id: str, f: ExtractedFact, entry: PersonaEntry, token: CapabilityToken,
                  report: dict[str, Any]) -> Optional[str]:
        """Store the fact in mem0 and say which stored fact it replaces, if any. Returns the mem0 id."""
        hits = self.sem.search(sid, f.text + " " + f.quote, 5, family=KIND_FAMILY.get(f.kind), min_score=0.0)
        label, target, reason, logs = "ADD", None, "NEW", []
        if hits and hits[0][1] >= SAME and hits[0][0].text.lower() == f.text.lower():
            label, reason = "NOOP", "DUPLICATE"
        elif hits and hits[0][1] >= NEAR:
            neigh = [{"index": i, "text": h.text, "kind": h.kind, "source": "student", "date": h.valid_from}
                     for i, (h, _) in enumerate(hits)]
            out, log = self.llm.call("pa.reconcile", "SP-PA-RECONCILE", {
                "candidate": {"text": f.text, "kind": f.kind, "quote": f.quote, "date": now_iso()},
                "neighbours": neigh}, ReconcileDecision, budgeted=False,
                check=lambda o: None if (o.label in ("ADD", "NOOP") and o.target_index is None) or
                (o.label in ("UPDATE", "SUPERSEDE") and o.target_index is not None and
                 0 <= o.target_index < len(hits)) else "target_index must index STORED for UPDATE/SUPERSEDE only")
            logs.append(log)
            if out is not None:  # a failed call adds: a duplicate is cheaper than a wrongly replaced fact
                label, target, reason = out.label, out.target_index, out.reason
        if label in ("UPDATE", "SUPERSEDE") and target is not None and \
                self._same_subject(sid, entry, hits[target][0]) is False:
            # "can't study on Sundays" vs "... Saturdays": both stay true, side by side
            label, target, reason = "ADD", None, "DIFFERENT_SUBJECT"
        tgt = hits[target][0] if target is not None and label in ("UPDATE", "SUPERSEDE") else None
        if tgt is not None and tgt.source_rank < 2:
            tgt, label, reason = None, "ADD", "OUTRANKED"  # something the student confirmed is never overwritten here
        # the persona entries this fact replaces: the one behind mem0's target, and any live entry of the same kind
        # the extractor filed under the same subject key ("Scored 14/30 in maths" -> "doing fine in maths now")
        subj = f.subject_key
        replaces = [x.entry_id for x in self.persona.live(sid, [f.kind]) if subj and subject_of(x) == subj and
                    x.provenance.turn_id != turn_id and x.provenance.source in ("USER_UTTERANCE", "STUDENT_CONFIRM")]
        if tgt is not None and tgt.persona_entry_id:
            replaces = list(dict.fromkeys([tgt.persona_entry_id, *replaces]))
        row = {"label": label, "reason": reason, "text": f.text, "neighbours": [(h.fact_id, s) for h, s in hits],
               "target": tgt.fact_id if tgt else None, "replaces": replaces,
               "llm_calls": [l.model_dump() for l in logs]}
        report["facts"].append(row)
        if label == "NOOP":
            return hits[0][0].fact_id
        try:
            fact = self.sem.add(token, SemanticFact(student_id=sid, text=f.text, kind=f.kind,
                                                    source_turn_ids=[turn_id], quote=f.quote, source_rank=2,
                                                    valid_from=self.eng.clock().isoformat()))
        except PersonaWriteError as ex:  # instruction-like text is never stored; the old fact stays valid
            row.update(label="REJECTED", reason=ex.code, target=None)
            return None
        if tgt is not None:  # supersede only once the new fact is actually stored
            self.sem.invalidate(token, sid, tgt.fact_id, "SUPERSEDED")
        return fact.fact_id

    def _same_subject(self, sid: str, entry: PersonaEntry, fact: SemanticFact) -> Optional[bool]:
        """True / False when both sides name a subject; None when either has none."""
        other = self.persona.get(sid, fact.persona_entry_id) if fact.persona_entry_id else None
        mine = frozenset((entry.value or {}).get("refs") or entry.subject_refs or [])
        theirs = frozenset((other.value or {}).get("refs") or other.subject_refs or []) if other else frozenset()
        return bool(mine & theirs) if mine and theirs else None

    # ================================================== kernel helpers
    def fulfilment_check(self, sid: str) -> list[dict[str, Any]]:
        """Move entries to FULFILLED or EXPIRED (code): registration, completed tests, retire rules."""
        now = self.eng.clock()
        tok = self.mint_kernel()
        prof = self.eng.student(sid).profile
        changed = []
        for e in self.persona.live(sid):
            new = None
            if e.kind == "INTENT" and e.value.get("action") == "TAKE_COURSE":
                code, term = e.value.get("course_code"), e.value.get("term")
                if code in prof.current_courses and term == prof.current_term or code in prof.completed_codes:
                    new = "FULFILLED"
                elif e.retire_rule and e.retire_rule.get("at") and date.fromisoformat(e.retire_rule["at"]) < now.date():
                    new = "EXPIRED"
            elif e.kind == "SCHEDULED_INTENT" and e.trigger and e.trigger.get("at") and \
                    parse_dt(e.trigger["at"]) + timedelta(days=1) < now and e.status == "ACTIVE" and e.fire_count == 0:
                new = "EXPIRED"
            elif e.kind in ("OBSERVATION", "OPEN_QUESTION") and e.review_at and \
                    date.fromisoformat(e.review_at) < now.date():
                new = "EXPIRED"
            elif e.retire_rule and e.retire_rule.get("kind") == "DATE" and e.retire_rule.get("at") and \
                    date.fromisoformat(str(e.retire_rule["at"])[:10]) < now.date():
                new = "EXPIRED"  # time-limited statements of any kind (RC2)
            if new:
                self.persona.set_status(tok, sid, e.entry_id, new)
                changed.append({"entry_id": e.entry_id, "status": new})
                if e.kind == "INTENT":
                    def ft(d: dict[str, Any], ok: bool = new == "FULFILLED") -> None:
                        a = d["reliability"]["follow_through"]
                        d["reliability"]["follow_through"] = [a[0] + (1 if ok else 0), a[1] + 1]
                    self.state.update(sid, ft)
        return changed

    def mint_kernel(self) -> CapabilityToken:
        # status changes are the kernel's: the agent asks the kernel's token factory (wired by the kernel)
        return self._kernel_token()

    _kernel_token: Callable[[], CapabilityToken] = lambda self: None  # type: ignore[assignment]

    # ================================================== learner profile (8.5), nightly, code only
    def learner_profile(self, sid: str) -> LearnerProfile:
        now = self.eng.clock()
        st = self.eng.student(sid)
        prev = self.state.learner(sid)
        lp = LearnerProfile(computed_at=now.isoformat(), disputes=prev.disputes if prev else [])
        # retention / rate / fluency / layers from the assessment engine's signals, when it knows the student
        sig: dict[str, Any] = {}
        if self.eng.has_tool("assessment.get_signals"):
            # the assessment engine keys students by its own id (the bridge pairs the two); use it when recorded
            aid = self.state.load(sid).get("assessment_student_id") or sid
            try:
                sig = self.eng.tool("assessment.get_signals", {"student_id": aid, "now": now.isoformat()})
            except Exception:  # noqa: BLE001  unknown to the assessment engine: no measured signals
                sig = {}
        # assessment.get_signals returns ``skills`` as a list of rows {skill, fluency, calib_bias, engaged_attempts,
        # mastery_low / mastery_mid / mastery_high, ...} (assessment_agent.engine.snapshot)
        for v in sig.get("skills") or []:
            if not isinstance(v, dict) or not v.get("skill") or not v.get("engaged_attempts"):
                continue  # a skill never tested says nothing about how the student learns
            sk = str(v["skill"])
            if isinstance(v.get("fluency"), (int, float)):
                lp.fluency[sk] = float(v["fluency"])
            bands = {b: v.get(f"mastery_{b}") for b in ("low", "mid", "high")}
            bands = {b: x for b, x in bands.items() if isinstance(x, (int, float))}
            if bands:
                lp.weak_band[sk] = min(bands, key=lambda b: (bands[b], b)).upper()  # type: ignore[assignment]
            if isinstance(v.get("calib_bias"), (int, float)):
                lp.calib_bias = max(lp.calib_bias, float(v["calib_bias"]))
        layers = sig.get("layer_error_rate") or {}
        if isinstance(layers, dict) and layers:
            top = max(layers, key=lambda k: layers[k] or 0)
            if top in ("L1", "L2", "L3", "L4", "L5") and (layers[top] or 0) > 0:
                lp.dominant_failure_layer = top  # type: ignore[assignment]
        # best windows from done vs planned by time window
        evs = [e for e in self.eng.calendar_events(sid, now - timedelta(days=28), now)
               if e.get("type") in ("STUDY_BLOCK", "ASSESSMENT") and e.get("status") in ("DONE", "MISSED")]
        tally: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for e in evs:
            w = window_of(parse_dt(e["start"]))
            tally[w][1] += 1
            tally[w][0] += e["status"] == "DONE"
        lp.best_windows = [WINDOW_RANGE[w] for w, (d, n) in sorted(tally.items(), key=lambda r: -_rate(*r[1]))
                           if n >= 2 and d / n >= 0.6][:2]
        # format weights: stated prior (5 units of evidence) moving toward measured gain per minute
        from recommendation_system.src.models import FORMAT_GROUPS
        raw_fw = st.preferences.format_weights or {}
        # stated weight per group = mean of its item formats' weights (older files may hold the group key itself)
        stated = {}
        for grp, fmts in FORMAT_GROUPS.items():
            vals = [float(raw_fw[x]) for x in fmts if x in raw_fw]
            if vals:
                stated[grp] = sum(vals) / len(vals)
            elif grp in raw_fw:
                stated[grp] = float(raw_fw[grp])
        measured = (sig.get("format_gain") or {}) if isinstance(sig.get("format_gain"), dict) else {}
        n_by = (sig.get("format_n") or {}) if isinstance(sig.get("format_n"), dict) else {}
        fw = {}
        for f in ("VIDEO", "TEXT", "INTERACTIVE"):
            ws = float(stated.get(f, 1 / 3))
            n = float(n_by.get(f, 0))
            wm = float(measured.get(f, ws))
            fw[f] = round((5 * ws + n * wm) / (5 + n), 4)
        tot = sum(fw.values()) or 1
        lp.format_weights = {k: round(v / tot, 4) for k, v in fw.items()}
        lp.session_cap_min = int(st.preferences.max_item_minutes or 60)
        self.state.update(sid, lambda d: d.__setitem__("learner_profile", lp.model_dump()))
        return lp

    # ================================================== onboarding handoff (D39)
    def from_onboarding(self, report: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
        """The assess.v1 report from onboarding -> what Personalize proposes. Pure: nothing is written here.

        entries     persona entries the student confirmed on onboarding's review screen (status ACTIVE, provenance
                    ONBOARDING, the report id as evidence), one per ``onboarding_key`` so a newer report supersedes
                    only what changed;
        open        OPEN_QUESTION entries for inputs no chat command can fill (CPI, credit cap, ledger): the buddy
                    knows they are unknown instead of asking a question whose answer nothing would store;
        followups   cards with a command behind the answer: the diagnostic offer (ASSESS.schedule on topics teaching
                    the selected skills) and missing weekly hours (PREF.update).
        """
        sid = report["student_id"]
        aid = f"{report['assessment_id']}#v{report.get('assessment_version', 1)}"
        con = report.get("constraints_and_preferences") or {}
        prof = report.get("profile") or {}
        goal = report.get("goal") or {}
        entries: list[PersonaEntry] = []

        def add(key: str, kind: str, text: str, value: dict[str, Any], refs: Optional[list[str]] = None,
                modality: Optional[str] = None) -> None:
            entries.append(PersonaEntry(
                student_id=sid, kind=kind, subject_refs=refs or [], text=text[:280],  # type: ignore[arg-type]
                value={**value, "onboarding_key": key}, modality=modality,  # type: ignore[arg-type]
                provenance=Provenance(source="ONBOARDING", evidence_ids=[aid]), confidence=1.0, status="ACTIVE",
                countersign={"rule": "ONBOARDING_CONFIRMED", "assessment_id": report["assessment_id"]}))

        def joined(blk: Optional[dict[str, Any]]) -> list[str]:
            blk = blk or {}
            return list(blk.get("labels") or []) + ([blk["other"]] if blk.get("other") else [])

        if goal.get("catalogue_id"):
            mod = "COMMITTED" if goal.get("commitment") == "committed" else "CONSIDERING"
            window = {"this_term": "by the end of this semester", "one_year": "within a year",
                      "two_years": "within two years", "graduation": "by graduation"}.get(goal.get("target_window") or "")
            add("goal.primary", "INTENT",
                f"Working towards {goal.get('resolved_name')}" + (f", {window}" if window else ""),
                {"goal_profile_id": goal["catalogue_id"], "commitment": goal.get("commitment"),
                 "target_window": goal.get("target_window"), "original_text": goal.get("original_text")},
                [f"goal:{goal['catalogue_id']}"], mod)
            secs = goal.get("secondaries") or ([goal["secondary"]] if goal.get("secondary") else [])
            for i, sec in enumerate(s for s in secs if (s or {}).get("goal_id")):
                # the first keeps its old key, so an older report's entry is updated, not duplicated
                add("goal.secondary" if i == 0 else f"goal.secondary.{sec['goal_id']}", "INTENT",
                    f"Also interested in {sec.get('name')}",
                    {"goal_profile_id": sec["goal_id"]}, [f"goal:{sec['goal_id']}"], "CONSIDERING")
        lead = {"job_company_type": "Would like to work at", "job_income": "Preferred starting income",
                "hs_degree": "Wants to study for", "hs_region": "Wants to study"}
        for qid, d in sorted((goal.get("scope") or {}).items()):
            words = (d or {}).get("label") or (d or {}).get("other")
            if words and qid in lead:
                add(f"goal.{qid}", "PREFERENCE", f"{lead[qid]}: {words}", {"field": qid, "value": words})
        if con.get("hours_per_week") is not None:
            add("hours_per_week", "CONSTRAINT",
                f"Can spend about {float(con['hours_per_week']):g} hours a week on the goal outside academics",
                {"field": "hours_per_week", "value": con["hours_per_week"]})
        if con.get("credit_cap_preferred") is not None:
            add("credit_cap", "PREFERENCE",
                f"Prefers not to exceed {float(con['credit_cap_preferred']):g} credits next semester",
                {"field": "credit_cap_preferred", "value": con["credit_cap_preferred"],
                 "note": "the student's own cap; the official range comes from the rulebook"})
        fm = con.get("formats") or {}
        if fm.get("ranked"):
            labels = {"notes": "concise notes", "chapters": "detailed chapters", "short_videos": "short videos",
                      "long_videos": "long videos", "worked_examples": "worked examples", "hands_on": "hands-on work",
                      "quizzes": "quizzes and mock tests"}
            add("formats", "PREFERENCE", "Prefers learning from " + ", ".join(labels.get(f, f) for f in fm["ranked"]),
                {"field": "formats", "value": fm["ranked"]})
        if con.get("blackouts_text"):
            add("blackouts", "CONSTRAINT", f"Plan around: {con['blackouts_text']}",
                {"field": "blackouts", "value": con["blackouts_text"]})
        if joined(prof.get("interests")):
            add("interests", "FACT", "Enjoys " + "; ".join(joined(prof.get("interests"))),
                {"field": "interests", "value": joined(prof.get("interests"))})
        if joined(prof.get("activities")):
            add("activities", "FACT", "Has done " + "; ".join(joined(prof.get("activities"))),
                {"field": "activities", "value": joined(prof.get("activities"))})
        ready = report.get("readiness") or {}
        add("starting_report", "FACT",
            f"Starting assessment: {str(ready.get('status') or 'provisional').replace('_', ' ')}"
            + (f"; {ready['coverage_note']}" if ready.get("coverage_note") else ""),
            {"assessment_id": report["assessment_id"], "assessment_version": report.get("assessment_version", 1),
             "readiness": ready, "top_priorities": (report.get("top_priorities") or [])[:3],
             "handoff_conditions": report.get("handoff_conditions") or []})

        missing = list(report.get("missing_inputs") or [])
        if con.get("credit_cap_preferred") is None:
            missing.append("preferred credit cap")
        open_ = [PersonaEntry(student_id=sid, kind="OPEN_QUESTION", text=f"Not known yet: {m}",
                              value={"onboarding_key": f"missing.{m}", "missing": m},
                              provenance=Provenance(source="ONBOARDING", evidence_ids=[aid]), confidence=1.0,
                              status="ACTIVE", countersign={"rule": "ONBOARDING_MISSING"})
                 for m in missing if m != "weekly hours"]  # weekly hours is asked as a card below

        followups: list[FollowUpRequest] = []
        if "weekly hours" in missing:
            opts = {"About 2 hours": 2, "About 5 hours": 5, "About 8 hours": 8, "More than 12": 13}
            followups.append(FollowUpRequest(
                student_id=sid, session_id="onboarding", about="preferences.hours_per_week", why_now="SLOT_MISSING",
                answer_type="CHOICE", options=list(opts),
                display_text="How many hours a week can you give your goal outside classes?", urgency=0.4,
                entry_confidence=1.0,
                option_commands={k: {"command": "PREF.update", "args": {"field": "hours_per_week", "value": v}}
                                 for k, v in opts.items()}))
        diag = report.get("diagnostic") or {}
        if diag.get("status") in cfg["diagnostic_ask_when"] and diag.get("selected_skill_ids"):
            topics = self._topics_for_skills(diag["selected_skill_ids"], int(cfg["diagnostic_max_topics"]))
            if topics:
                day = (self.eng.clock() + timedelta(days=int(cfg["diagnostic_days_ahead"]))).date().isoformat()
                names = ", ".join(self.kb.topic_label(t) for t in topics)
                yes = "Yes, book it"
                followups.append(FollowUpRequest(
                    student_id=sid, session_id="onboarding", about="assessment.onboarding_diagnostic",
                    why_now="SLOT_MISSING", answer_type="CHOICE", options=[yes, "Not now"],
                    display_text=f"Want a short check on {names}? It tells me where to start."[:280],
                    urgency=0.3, entry_confidence=1.0,
                    option_commands={yes: {"command": "ASSESS.schedule", "args": {"topic_ids": topics, "date": day}}}))
        return {"entries": entries, "open": open_, "followups": followups}

    def _topics_for_skills(self, skill_ids: list[str], limit: int) -> list[str]:
        """One topic per skill (an intro topic first), in skill order: what ASSESS.schedule books a test on."""
        out: list[str] = []
        for skill in skill_ids:
            cands = sorted((t for t in self.kb.topics.values() if any(x.skill_id == skill for x in t.teaches)),
                           key=lambda t: (not t.intro, t.id))
            if cands and cands[0].id not in out:
                out.append(cands[0].id)
            if len(out) >= limit:
                break
        return out
