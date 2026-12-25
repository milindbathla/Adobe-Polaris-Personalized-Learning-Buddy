"""What the agent may call, which calls are writes, what each write changes, and how a card describes it
(chat_agent_plan.md sections 4 and 5). Tool names and their flags come from the gateway; this file only adds the
chat agent's own rules on top."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

# Writes that never need a card (plan 5.1): a quiz the student asked for is added to their Quizzes tab (removable
# there, nothing graded or written yet); generate_items only adds draft questions.
NO_CARD_WRITES = frozenset({"quiz.add_topic_quiz", "assessment.generate_items"})

# Gateway tools the chat never calls, with what to use instead. The chat never runs a quiz: it picks the topic through
# the prerequisite rule in code (quiz.plan_topic, D132) and adds it to the Quizzes tab, which keeps
# assessment.start_session (D166).
_IN_QUIZZES_TAB = "quizzes are not run in the chat: add one to the Quizzes tab with quiz.add_topic_quiz"
CHAT_FORBIDDEN: dict[str, str] = {
    **{name: _IN_QUIZZES_TAB for name in ("assessment.start_session", "quiz.start_topic_quiz", "assessment.next_item",
                                          "assessment.submit_attempt", "assessment.finish_session")},
}

# Subagents never write (plan 7), except starting a draft-question job.
SUBAGENT_ALLOWED_WRITES = frozenset({"assessment.generate_items"})

# calendar.user_edit runs with the student's own privileges; the agent creates only these types (plan 4.7)
CREATABLE_EVENT_TYPES = frozenset({"MISC", "CAMPUS", "STUDY_BLOCK"})

# writes after which the weekly plan is rebuilt by code, so the student does not get a second card for it
CALENDAR_WRITES = frozenset({"calendar.user_edit", "calendar.add_exam", "calendar.book_test", "calendar.reorder_blocks"})

# chat tools served by this service (plan 6.2); read-only
CHAT_TOOLS: dict[str, dict[str, Any]] = {
    "chat.search": {
        "description": "Search this student's earlier chats (student and assistant words) by words; returns hits "
                       "with session id, seq, date, role and a short quote, best first.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
            "query": {"type": "string"}, "from": {"type": "string", "description": "ISO date or datetime"},
            "to": {"type": "string"}, "role": {"type": "string", "enum": ["student", "assistant"]},
            "limit": {"type": "integer"}}}},
    "chat.get": {
        "description": "The messages around one hit of chat.search: give its session_id and seq.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["session_id", "around_seq"],
                       "properties": {"session_id": {"type": "string"}, "around_seq": {"type": "integer"},
                                      "before": {"type": "integer"}, "after": {"type": "integer"}}}},
    "chat.sessions": {
        "description": "This student's chat sessions, newest first, with start and end time and a short summary.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {
            "from": {"type": "string"}, "to": {"type": "string"}, "limit": {"type": "integer"}}}},
    "chat.changes": {
        "description": "Changes proposed in earlier chats and what happened to them (applied, declined, undone, "
                       "failed): tool, arguments, target, the value before, the result, and dates.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {
            "from": {"type": "string"}, "to": {"type": "string"},
            "target": {"type": "string", "description": "prefix of the target, e.g. pins, goal, preferences, event:"},
            "limit": {"type": "integer"}}}},
}

# focus-timer tools served by this service: act immediately on the UI focus timer + study log (no card needed)
TIMER_TOOLS: dict[str, dict[str, Any]] = {
    "timer.status": {
        "description": "Read the student's live Focus Timer state (mode, status, phase, remaining seconds, configured "
                       "minutes) and any active study session.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {}},
    },
    "timer.start": {
        "description": "Start the student's live Focus Timer right away. Defaults to countdown when minutes are given, "
                       "or pomodoro / stopwatch when asked.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {
            "mode": {"type": "string", "enum": ["countdown", "pomodoro", "stopwatch"],
                     "description": "countdown (fixed minutes), pomodoro (focus + breaks), or stopwatch (count up)"},
            "minutes": {"type": "integer",
                        "description": "Focus/countdown length in minutes (1-240 for countdown, 1-120 for pomodoro)"},
            "short_break_minutes": {"type": "integer", "description": "Pomodoro short break minutes (1-60)"},
            "long_break_minutes": {"type": "integer", "description": "Pomodoro long break minutes (1-90)"},
            "sound": {"type": "boolean", "description": "Whether to play a soft beep when a phase ends"},
            "course_code": {"type": "string", "description": "Optional course code to tag the study session"},
            "topic": {"type": "string", "description": "Optional topic name to tag the study session"},
        }},
    },
    "timer.pause": {
        "description": "Pause the running Focus Timer (for stopwatch, stops and saves the session).",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {}},
    },
    "timer.resume": {
        "description": "Resume a paused Focus Timer.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {}},
    },
    "timer.stop": {
        "description": "Stop and reset the Focus Timer back to idle, saving any focus time >= 1 minute.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {
            "note": {"type": "string", "description": "Optional short note about what the student studied"},
        }},
    },
    "timer.skip": {
        "description": "Skip the current countdown or pomodoro phase (e.g. skip break to next focus round).",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {}},
    },
    "timer.configure": {
        "description": "Change Focus Timer settings (mode, durations, or sound) without starting it.",
        "parameters": {"type": "object", "additionalProperties": False, "properties": {
            "mode": {"type": "string", "enum": ["countdown", "pomodoro", "stopwatch"]},
            "minutes": {"type": "integer"},
            "short_break_minutes": {"type": "integer"},
            "long_break_minutes": {"type": "integer"},
            "sound": {"type": "boolean"},
        }},
    },
}


# "Based on:" line under a reply: first matching prefix of a tool that was read this turn
SOURCES = (("recommendation.check_plan_rules", "Academic rules"), ("recommendation.get_rulebook", "Academic rules"),
           ("recommendation.", "Your plan"), ("calendar.", "Your calendar"), ("assessment.", "Your quiz results"),
           ("quiz.", "Your quiz results"), ("chat.", "Earlier chats"), ("recall_memory", "What you told me"))


def source_of(tool: str) -> Optional[str]:
    return next((label for prefix, label in SOURCES if tool.startswith(prefix)), None)


def is_write(spec: dict[str, Any]) -> bool:
    return bool(spec.get("mutates"))


def needs_card(tool: str, spec: dict[str, Any]) -> bool:
    return is_write(spec) and tool not in NO_CARD_WRITES


def target_of(tool: str, args: dict[str, Any]) -> str:
    """What a write changes. Only one card per target may wait for an answer (TARGET_BUSY)."""
    if tool == "calendar.user_edit":
        p = args.get("payload") or {}
        return f"event:{p.get('event_id') or 'new'}"
    if tool == "calendar.add_exam":
        return f"exam:{args.get('exam_id')}"
    if tool == "recommendation.add_short_goal":
        return f"short_goal:{args.get('goal_id')}"
    if tool == "calendar.book_test":
        return f"test:{args.get('topic_id') or 'series'}"
    if tool == "recommendation.swap_material":
        return f"material:{args.get('topic_id')}"
    if tool == "calendar.reorder_blocks":
        return "event:" + "+".join(sorted(args.get("event_ids") or []))
    if tool == "calendar.replace_block":
        return f"event:{args.get('event_id')}"
    return {
        "recommendation.set_pins": "pins", "recommendation.confirm_courses": "courses", "recommendation.switch_goal": "goal",
        "recommendation.update_preferences": "preferences", "recommendation.update_record": "record",
        "recommendation.set_rule_settings": "rule_settings", "recommendation.record_rule_waiver": "rule_waiver",
        "recommendation.revert_plan": "plan", "recommendation.replan": "plan"
    }.get(tool, tool)


def check_policy(tool: str, args: dict[str, Any]) -> Optional[str]:
    """The chat agent's own limits on top of the engines' checks. Returns the reason a write is refused."""
    if tool == "calendar.user_edit":
        p = args.get("payload") or {}
        act = str(p.get("action", "")).upper()
        if act not in ("CREATE", "UPDATE", "MOVE", "LOCK", "DONE", "CANCEL"):
            return "payload.action must be one of CREATE, UPDATE, MOVE, LOCK, DONE, CANCEL"
        if act == "CREATE":
            t = str((p.get("event_data") or {}).get("type", "MISC")).upper()
            if t not in CREATABLE_EVENT_TYPES:
                return f"only {sorted(CREATABLE_EVENT_TYPES)} events can be created from the chat, not {t}"
        elif not p.get("event_id"):
            return f"payload.event_id is required for {act}"
    if tool == "recommendation.replan" and args.get("event") not in (None, *REPLAN_EVENTS):
        # a student with no plan yet (onboarded before choosing a goal) needs a full first build: "initial" and
        # goal.changed rebuild everything, as profile.changed does; each is still a card the student confirms
        return ("from the chat, replan with one of " + ", ".join(REPLAN_EVENTS) +
                "; profile.changed (or initial, for a student with no plan yet) rebuilds the whole plan")
    return None


def describe(tool: str, args: dict[str, Any], before: Any = None) -> tuple[str, list[str]]:
    """Card title and lines, built from the arguments by code (the model never writes card text)."""
    a = args
    if tool == "recommendation.set_pins":
        pins = a.get("pins") or []
        lines = [f"Lock {p.get('code')} into {p.get('term')}" for p in pins] or ["Remove all course locks"]
        old = {p.get("code") for p in (before or {}).get("pins", [])} if isinstance(before, dict) else set()
        gone = sorted(old - {p.get("code") for p in pins})
        if gone:
            lines.append("Unlock " + ", ".join(gone))
        return "Change your locked courses", lines + ["Your plan is rebuilt with these locks."]
    if tool == "recommendation.switch_goal" and isinstance(before, dict) and before.get("profile_ref") and (
            before["profile_ref"] == a.get("new_profile_ref")):
        # the same goal with a new date: a deadline change, not a switch
        return "Change your goal's deadline", [f"Goal: {a.get('new_profile_ref')} (unchanged)",
                                               f"New target date: {a.get('target_date')}"
                                               + (f" (was {before['target_date']})" if before.get("target_date") else ""),
                                               "Your plan is paced to the new date when you next plan or build your week."]
    if tool == "recommendation.switch_goal":
        lines = [f"New main goal: {a.get('new_profile_ref')}"]
        if a.get("target_date"):
            lines.append(f"Target date: {a['target_date']}")
        if isinstance(before, dict) and before.get("profile_ref"):
            lines.append(f"Replaces: {before['profile_ref']}")
        # only the goal is written (the engine does not replan): planning courses is the next step, on their say
        return "Switch your goal", lines + ["Your current plan stays as it is until you ask me to plan around this goal."]
    if tool == "recommendation.update_preferences":
        lines = [_preference(k, v) for k, v in (a.get("patch") or {}).items()]
        if a.get("reject_items"):
            lines.append("Stop recommending: " + ", ".join(a["reject_items"]))
        if a.get("unreject_items"):
            lines.append("Recommend again: " + ", ".join(a["unreject_items"]))
        if a.get("completed_items"):
            lines.append("Mark done: " + ", ".join(a["completed_items"]))
        return "Change your study preferences", lines or ["No change"]
    if tool == "recommendation.swap_material":
        return "Swap study material", [f"Use {a.get('to_ref_id')} for {a.get('topic_id')}",
                                     "Your week and its times stay as they are."]
    if tool == "recommendation.update_record":
        lines = [f"Passed {c.get('code')} ({c.get('grade', '')}, {c.get('term', '')})" for c in a.get("completed") or []]
        lines += [f"Backlog {b.get('code')} ({b.get('failed_term', '')})" for b in a.get("backlogs") or []]
        lines += [f"Clear backlog {c}" for c in a.get("clear_backlogs") or []]
        if a.get("current_courses") is not None:
            lines.append("Courses this term: " + (", ".join(a["current_courses"]) or "none"))
        if a.get("cpi") is not None:
            lines.append(f"CPI: {a['cpi']}")
        if a.get("close_term"):
            lines.append("Close this term and move to the next")
        return "Update your academic record", lines or ["No change"]
    if tool == "recommendation.confirm_courses":
        lines = [f"Take up {c.get('code')} in {c.get('term')}" for c in a.get("courses") or []]
        return "Confirm your courses", lines + ["Their skills join your skill set and your plan is rebuilt."]
    if tool == "recommendation.add_short_goal":
        lines = [f"{k.get('skill_id')} to level {k.get('target_level')}" for k in a.get("skills") or []]
        return "Add a short-term goal", lines + [f"By {a.get('target_date')}",
                                                 "Its topics are planned as preparation, and your weekly plan is rebuilt."]
    if tool == "recommendation.set_rule_settings":
        return "Change how strict a rule is", [f"{r}: {_short(v)}" for r, v in (a.get("rules") or {}).items()]
    if tool == "recommendation.record_rule_waiver":
        w = a.get("waiver") or {}
        return "Record a rule waiver", [f"Rule {w.get('rule_id')}, reference {w.get('reference')}, "
                                        f"granted by {w.get('granted_by')} on {w.get('date')}"]
    if tool == "recommendation.revert_plan":
        return "Go back to an older plan", [f"Make plan version {a.get('to_version')} current again"]
    if tool == "recommendation.replan":
        return "Rebuild your plan", [f"Rebuild after: {REPLAN_EVENTS.get(a.get('event'), a.get('event'))}"]
    if tool == "calendar.book_test":
        t = (before or {}).get("topic") if isinstance(before, dict) else None
        if a.get("frequency"):
            until = f", until {a['until']}" if a.get("until") else ""
            return "Book a repeating quiz", [f"A quiz {a['frequency']} from {when(a.get('start'))}{until}, "
                                             f"{a.get('minutes') or 30} minutes",
                                             "Each one is on a topic you studied since the last, weakest first."]
        name = (t or {}).get("title") or a.get("topic_id")
        lines = [f"Test on {name}" + (f" ({t['course_code']})" if t and t.get("course_code") else ""),
                 f"{when(a.get('start'))}, {a.get('minutes') or 30} minutes"]
        return "Book a test", lines
    if tool in ("calendar.reorder_blocks", "calendar.replace_block"):
        lines = list((before or {}).get("lines") or []) if isinstance(before, dict) else []
        return ("Change the order of your study blocks" if tool == "calendar.reorder_blocks"
                else "Replace a study block"), lines + ["Your week is rebuilt once, after the change."]
    if tool == "calendar.add_exam":
        return "Add an exam to your calendar", [f"Exam: {a.get('exam_id')}", "Its preparation time is planned in."]
    if tool == "calendar.user_edit":
        return _describe_edit(a.get("payload") or {}, before)
    return f"Run {tool}", [_short(a)]


def _describe_edit(p: dict[str, Any], before: Any) -> tuple[str, list[str]]:
    act = str(p.get("action", "")).upper()
    ev = before if isinstance(before, dict) else {}
    name = ev.get("title") or p.get("event_id") or ""
    patch = p.get("patch") or {}
    if act == "CREATE":
        d = p.get("event_data") or {}
        lines = [f"{d.get('title')} ({_word(str(d.get('type', 'MISC')).upper())})", span(d.get("start"), d.get("end"))]
        if d.get("rrule"):
            lines.append(f"Repeats: {d['rrule']}")
        return "Add to your calendar", lines
    if act in ("MOVE", "UPDATE"):
        lines = [f"{name}: from {when(ev.get('start'))} to {when(patch.get('start'))}" if "start" in patch else str(name)]
        lines += [f"{k}: {_short(_word(v))}" for k, v in patch.items() if k not in ("start", "end")]
        if ev.get("type") == "STUDY_BLOCK":
            lines.append("The moved block is kept by later replans.")
        return ("Move an event" if act == "MOVE" or "start" in patch else "Change an event"), lines
    if act == "DONE":
        return "Mark as done", [str(name)] + ([f"Took {patch['hours']} h"] if patch.get("hours") else [])
    if act == "LOCK":
        return "Lock an event", [f"{name}: {_word(patch.get('lock', 'SOFT'))}"]
    if act == "CANCEL":
        return "Cancel an event", [str(name), "This can't be undone from the chat."]
    return "Change your calendar", [str(name)]


def _short(v: Any, n: int = 120) -> str:
    s = _words(v)
    return s if len(s) <= n else s[:n] + "..."


# ---------------------------------------------------------------------- plain words for what the student reads
# stream names in the recommender's own sentences
STREAMS = {"GOAL_PRIMARY": "Main goal", "GOAL_SECONDARY": "Second goal", "GRADUATION": "Degree", "BACKLOG": "Backlog",
           "EXPLORE": "Career exploration", "STUDY_BLOCK": "study block"}
# values of calendar fields: type, lock, status
WORDS = {"STUDY_BLOCK": "study block", "CAMPUS": "campus event", "MISC": "personal", "ASSESSMENT": "test",
         "HARD": "fixed", "SOFT": "moves only with your OK", "FLEXIBLE": "free to move",
         "SCHEDULED": "scheduled", "DONE": "done", "MISSED": "missed", "CANCELLED": "cancelled"}
REPLAN_EVENTS = {"calendar.changed": "calendar changes", "preferences.changed": "preference changes",
                 "evidence.recorded": "new results", "profile.changed": "record changes",
                 "goal.changed": "goal changes", "initial": "a full first plan",
                 "plan.requested": "a request to plan", "schedule.requested": "a request to schedule"}
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")  # 0 = Monday, as in study_windows
TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)?")


def _word(v: Any) -> Any:
    return WORDS.get(v, v) if isinstance(v, str) else v


def _clock(hour: int, minute: int) -> str:
    return f"{hour % 12 or 12}:{minute:02d} {'am' if hour % 24 < 12 else 'pm'}"


def _time(v: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(v) if isinstance(v, str) and "T" in v else None
    except ValueError:
        return None


def when(v: Any) -> str:
    """"Sun 6 Dec, 6:00 pm", in the timestamp's own offset; anything that is not a timestamp is returned as it is."""
    d = _time(v)
    return f"{d:%a} {d.day} {d:%b}, {_clock(d.hour, d.minute)}" if d else str(v)


def span(start: Any, end: Any = None) -> str:
    if not end:
        return when(start)
    a, b = _time(start), _time(end)
    if a and b and a.date() == b.date():
        return f"{when(start)} to {_clock(b.hour, b.minute)}"
    return f"{when(start)} to {when(end)}"


def plain(text: Any) -> str:
    """An engine's sentence with its timestamps and stream names made readable."""
    s = TIMESTAMP.sub(lambda m: when(m.group(0)), str(text))
    return re.sub(rf"\b({'|'.join(STREAMS)})\b", lambda m: STREAMS[m.group(1)], s)


def _words(v: Any) -> str:
    """Any card value in words: never a Python repr."""
    if isinstance(v, dict):
        return ", ".join(f"{str(k).replace('_', ' ')} {_words(x)}" for k, x in v.items()) or "none"
    if isinstance(v, (list, tuple)):
        return ", ".join(_words(x) for x in v) or "none"
    if isinstance(v, bool):
        return "yes" if v else "no"
    return "none" if v is None else plain(v)


def _window(w: Any) -> str:
    try:
        days = sorted({int(d) for d in w["days"]})
        times = [_clock(*(int(x) for x in str(w[k]).split(":")[:2])) for k in ("start", "end")]
        named = {tuple(range(7)): "every day", (0, 1, 2, 3, 4): "weekdays", (5, 6): "weekends"}
        label = named.get(tuple(days)) or ", ".join(DAYS[d] for d in days)
    except (KeyError, TypeError, ValueError, IndexError):  # model-written values: never a crashed card
        return _words(w)
    return f"{label}, {times[0]} to {times[1]}"


# requirement slots of a programme, as the recommender codes them
SLOTS = {"DC_ALT": "core option", "DC": "department core", "DE": "department elective", "OE": "open elective",
         "IC": "institute core", "HSS": "humanities and social sciences", "ESO": "engineering science"}
# an id as the knowledge base writes them (sk_algorithms, g_software_sde, t1:G17), with any backticks round it
ID = re.compile(r"`?\b([A-Za-z][A-Za-z0-9]*(?:[_:][A-Za-z0-9]+)+)\b`?")


def in_words(v: Any) -> Any:
    """A tool result as the model sees it: slot and stream codes in words, so it has none to repeat."""
    if isinstance(v, list):
        return [in_words(x) for x in v]
    if not isinstance(v, dict):
        return v
    out: dict[str, Any] = {}
    for k, x in v.items():
        if k in ("remaining_slot_credits", "unmet_slot_credits") and isinstance(x, dict):
            x = {SLOTS.get(s, s): n for s, n in x.items()}
        elif k == "slot" and isinstance(x, str):
            x = SLOTS.get(x, x)
        elif k == "stream" and isinstance(x, str):
            x = STREAMS.get(x, x)
        elif k == "why" and isinstance(x, str):
            x = re.sub(rf"\b({'|'.join(SLOTS)})\b", lambda m: SLOTS[m.group(1)], x)
        else:
            x = in_words(x)
        out[k] = x
    return out


def ids_in(text: str, names: dict[str, str]) -> dict[str, str]:
    return {m.group(1): names[m.group(1)] for m in ID.finditer(text) if m.group(1) in names}


def named(text: str, names: dict[str, str]) -> str:
    """What the student reads: a known id becomes its name ("Name (id)" does not become the name twice)."""
    found = ids_in(text, names)
    out = ID.sub(lambda m: names.get(m.group(1), m.group(0)), text)
    for n in set(found.values()):
        out = re.sub(rf"({re.escape(n)}\**)\s*\(\s*{re.escape(n)}\s*\)", r"\1", out)
    return out


# what a tool is, for a student, when the model names one anyway ("we'll use switch_goal")
TOOL_WORDS = {"switch_goal": "a new main goal", "add_short_goal": "a short-term goal",
              "update_preferences": "your study settings", "set_pins": "a course lock", "revert_plan": "your earlier plan",
              "replan": "a fresh plan", "add_exam": "an exam on your calendar", "book_test": "a test on your calendar",
              "user_edit": "a calendar change", "add_topic_quiz": "a quiz"}


def no_tools(text: str, tools: Any) -> str:
    """What the student reads: a tool's name, which the prompt already forbids, said as what it does. A bare name is
    matched only when it has an underscore, so the plain word "replan" in a sentence is left alone."""
    full = {str(t) for t in tools}
    names = full | {t.rsplit(".", 1)[-1] for t in full if "_" in t.rsplit(".", 1)[-1]}
    if not names:
        return text
    alt = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    rx = re.compile(rf"(?:\bthe\s+)?`?(?<![\w.])({alt})(?!\w|\.\w)`?(?:\s+(?:tool|action|call)s?\b)?", re.I)

    def say(m: re.Match[str]) -> str:
        short = m.group(1).rsplit(".", 1)[-1].lower()
        out = TOOL_WORDS.get(short) or short.replace("_", " ")
        return out[:1].upper() + out[1:] if m.group(0)[:1].isupper() else out  # "The x tool ..." opens a sentence
    return rx.sub(say, text)


def annotated(text: str, names: dict[str, str]) -> str:
    """What the model reads: each known id with its name beside it."""
    return ID.sub(lambda m: f"{m.group(0)} ({names[m.group(1)]})"
                  if m.group(1) in names and not text.startswith(" (", m.end()) else m.group(0), text)


def _preference(key: str, v: Any) -> str:
    if key == "goal_hours" and isinstance(v, dict):  # the keys are goal ids: kept whole, named on the way out
        return "Weekly hours per goal: " + (", ".join(f"{g} {_words(h)} hours" for g, h in v.items()) or "none")
    if key == "study_windows" and isinstance(v, list):
        return "Study time: " + ("; ".join(_window(w) for w in v) or "none")
    if key == "max_item_minutes" and v is not None:
        return f"Longest single item: {_words(v)} minutes"
    if key == "format_weights" and isinstance(v, dict):
        v = {str(k).lower().replace("_", " "): x for k, x in v.items()}
    if key == "exam_mode":
        v = {"default": "keep goal study and add exam revision",
             "focus_courses": "focus on your courses, with lighter goal study",
             "keep_goal_hours": "keep goal hours as usual, with no extra revision"}.get(str(v), v)
    label = {"hours_per_week": "Study hours a week", "format_weights": "Preferred formats",
             "excluded_subjects": "Don't recommend subjects",
             "excluded_skills": "Don't recommend skills", "excluded_depts": "Don't recommend departments",
             "focus_skills": "Focus on skills", "exam_mode": "In exam weeks", "timezone": "Time zone"}
    return f"{label.get(key, str(key).replace('_', ' '))}: {_short(v)}"


def slim_traces(res: Any) -> Any:
    """A planned course's reason_trace, for the model, keeps only the skill it builds: its goal and rule ids repeat
    the course's stream and why. A six-term plan (13k characters) was cut at 12k and the chat said "the rest is cut
    off"; the reviewer saw even less. The website reads the full trace from the gateway, not from here."""
    if isinstance(res, dict):
        return {k: ({"gap_skill": v["gap_skill"]} if k == "reason_trace" and isinstance(v, dict) and v.get("gap_skill")
                    else None if k == "reason_trace" and isinstance(v, dict) else slim_traces(v))
                for k, v in res.items()}
    if isinstance(res, list):
        return [slim_traces(v) for v in res]
    return res
