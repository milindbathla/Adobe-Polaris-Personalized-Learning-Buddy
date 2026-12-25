"""What the student sees while a reply is being made ("Checking your plan..."), D182.

One short, fixed line per step: the guard, the main model, a tool, a helper, the review. Nothing here is written by a
model. Each line has a few fixed wordings (VARIANTS): a step picks one at random, and a step that runs long moves on to
the next wording every ROTATE_S seconds, so a slow wait still reads as moving. The lines for the turn in progress are kept in memory, per student, and read by the website while its
``POST /api/turn`` is still waiting (``GET /api/students/{sid}/progress`` to poll, ``.../progress/stream`` for SSE).
"""
from __future__ import annotations

import random
import threading
import time
from typing import Any, Callable, Optional, Sequence

STALE_S = 180  # a turn that died before ending stops showing as active after this long
ROTATE_S = 4.0  # a step still running after this long shows its next wording

STEPS = {
    "start": "Reading your message...", "guard": "Checking your message...", "think": "Thinking...",
    "helper": "A helper is working on part of this...", "review": "Reviewing the answer...",
    "facts": "Checking the facts in my answer...", "card": "Applying your change...", "memory": "Remembering what you told me...",
}
# first match wins: an exact tool name, then its prefix
TOOLS = {
    "load_skill": "Getting the right tools ready...", "spawn_agent": "Asking a helper to look into it...",
    "agent_status": "Checking on the helper...", "recall_memory": STEPS["memory"],
    "knowledge.answer": "Looking that up in the course catalogue...",
    "recommendation.get_plan": "Reading your plan...", "recommendation.list_plans": "Reading your plan...",
    "recommendation.explain_item": "Finding out why that is in your plan...",
    "recommendation.get_gaps": "Checking your skill gaps...", "recommendation.get_skill_progress": "Checking your progress...",
    "recommendation.get_record": "Reading your academic record...", "recommendation.check_plan_rules": "Checking the academic rules...",
    "recommendation.get_rulebook": "Checking the academic rules...", "recommendation.replan": "Rebuilding your plan...",
    "recommendation.hours_options": "Working out what fits in your hours...",
    "calendar.free_slots": "Finding free time in your week...", "calendar.conflicts": "Checking for clashes...",
    "calendar.book_test": "Preparing your test...", "calendar.add_exam": "Preparing the exam for your calendar...",
}
PREFIXES = (("recommendation.", "Checking your plan..."), ("calendar.", "Looking at your calendar..."),
            ("quiz.", "Getting your quiz ready..."), ("assessment.", "Getting your quiz ready..."),
            ("chat.", "Looking back at earlier chats..."), ("timer.", "Setting up your timer..."),
            ("mood.", "Thinking about how you are doing..."))
WRITE = "Preparing a change for you to confirm..."


def tool_line(name: str, writes: bool = False) -> str:
    if writes:
        return WRITE
    return TOOLS.get(name) or next((t for p, t in PREFIXES if name.startswith(p)), "Working on it...")



# Other wordings of the same line, all fixed text; the key (the line above) is always one of them.
VARIANTS: dict[str, tuple[str, ...]] = {
    "Reading your message...": ("Reading your message...", "Taking in what you asked...", "Looking at your question..."),
    "Checking your message...": ("Checking your message...", "Making sure I've got this right...",
                                 "Going over what you said..."),
    "Thinking...": ("Thinking...", "Working out the best answer...", "Putting it together...",
                    "Thinking it through...", "Weighing up the options..."),
    "A helper is working on part of this...": ("A helper is working on part of this...",
                                               "Splitting this up to go faster...", "Getting help on one part..."),
    "Reviewing the answer...": ("Reviewing the answer...", "Double-checking my answer...", "Reading it over once more..."),
    "Checking the facts in my answer...": ("Checking the facts in my answer...", "Making sure the details are right...",
                                           "Checking course names and dates..."),
    "Applying your change...": ("Applying your change...", "Making that change now...", "Saving your change..."),
    "Remembering what you told me...": ("Remembering what you told me...", "Thinking back to what you said...",
                                        "Recalling our earlier chats..."),
    "Getting the right tools ready...": ("Getting the right tools ready...", "Getting set up for this...",
                                         "Lining things up..."),
    "Asking a helper to look into it...": ("Asking a helper to look into it...", "Handing part of this off...",
                                           "Getting a second pair of eyes on this..."),
    "Checking on the helper...": ("Checking on the helper...", "Seeing how the helper is doing...",
                                  "Waiting on the helper's part..."),
    "Looking that up in the course catalogue...": ("Looking that up in the course catalogue...",
                                                   "Searching the course catalogue...", "Finding that in the catalogue..."),
    "Reading your plan...": ("Reading your plan...", "Going through your plan...", "Opening up your plan..."),
    "Finding out why that is in your plan...": ("Finding out why that is in your plan...",
                                                "Tracing why that was picked...", "Looking at the reasons behind it..."),
    "Checking your skill gaps...": ("Checking your skill gaps...", "Seeing where you could grow...",
                                    "Looking at what to work on next..."),
    "Checking your progress...": ("Checking your progress...", "Looking at how far you've come...",
                                  "Adding up your progress..."),
    "Reading your academic record...": ("Reading your academic record...", "Going through your grades...",
                                        "Looking at your past courses..."),
    "Checking the academic rules...": ("Checking the academic rules...", "Making sure it fits the rules...",
                                       "Going through the rulebook..."),
    "Rebuilding your plan...": ("Rebuilding your plan...", "Reworking your plan...", "Fitting the pieces together..."),
    "Working out what fits in your hours...": ("Working out what fits in your hours...", "Fitting things into your week...",
                                               "Balancing your hours..."),
    "Finding free time in your week...": ("Finding free time in your week...", "Looking for open slots...",
                                          "Scanning your week for gaps..."),
    "Checking for clashes...": ("Checking for clashes...", "Making sure nothing overlaps...",
                                "Looking for anything that collides..."),
    "Preparing your test...": ("Preparing your test...", "Setting up your test...", "Getting your test ready..."),
    "Preparing the exam for your calendar...": ("Preparing the exam for your calendar...",
                                                "Adding the exam to your calendar...", "Getting the exam date in..."),
    "Checking your plan...": ("Checking your plan...", "Looking through your plan...", "Going over your plan..."),
    "Looking at your calendar...": ("Looking at your calendar...", "Checking your schedule...", "Opening your calendar..."),
    "Getting your quiz ready...": ("Getting your quiz ready...", "Picking good questions...", "Setting up your quiz..."),
    "Looking back at earlier chats...": ("Looking back at earlier chats...", "Searching what we talked about...",
                                         "Finding that earlier conversation..."),
    "Setting up your timer...": ("Setting up your timer...", "Getting your timer ready...", "Starting your timer..."),
    "Thinking about how you are doing...": ("Thinking about how you are doing...", "Checking in on how you feel...",
                                            "Taking a moment to check on you..."),
    "Preparing a change for you to confirm...": ("Preparing a change for you to confirm...",
                                                 "Drafting a change for you to approve...",
                                                 "Getting a change ready for your OK..."),
    "Working on it...": ("Working on it...", "On it...", "Still working on this...", "Almost there..."),
}


def wordings(line: str) -> tuple[str, ...]:
    return VARIANTS.get(line) or (line,)


class Progress:
    def __init__(self, choose: Optional[Callable[[Sequence[str]], int]] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._turns: dict[str, dict[str, Any]] = {}
        self._choose = choose or (lambda xs: random.randrange(len(xs)))  # tests pass a fixed choice
        self._clock = clock

    def start(self, sid: str, turn_id: str) -> None:
        with self._lock:
            self._turns[sid] = {"turn_id": turn_id, "events": [], "done": False, "at": self._clock()}
        self.say(sid, "start", STEPS["start"])

    def say(self, sid: str, step: str, text: str) -> None:
        """``text`` is the line's key (a key of VARIANTS); the event shows one of its wordings."""
        with self._lock:
            t = self._turns.get(sid)
            if t and not t["done"] and (not t["events"] or t["events"][-1]["key"] != text):  # no repeats
                pick = self._choose(wordings(text))
                t["events"].append({"seq": len(t["events"]) + 1, "step": step, "text": wordings(text)[pick],
                                    "key": text, "pick": pick})
                t["at"] = self._clock()

    def draft(self, sid: str, text: str) -> None:
        """The reply so far, while the model writes it (agent._streamer); "" hides it again (a rewrite is coming)."""
        with self._lock:
            t = self._turns.get(sid)
            if t and not t["done"]:
                t["draft"] = text
                t["at"] = self._clock()

    def end(self, sid: str) -> None:
        with self._lock:
            if sid in self._turns:
                self._turns[sid]["done"] = True

    def read(self, sid: str, after: int = 0) -> dict[str, Any]:
        """{active, turn_id, latest, events (those after ``after``)}; no turn yet reads as inactive. ``latest`` moves
        to the step's next wording every ROTATE_S seconds while the step runs."""
        with self._lock:
            t = self._turns.get(sid)
            if not t:
                return {"active": False, "turn_id": None, "latest": None, "draft": "", "events": []}
            ev = t["events"]
            quiet = self._clock() - t["at"]
            live = not t["done"] and quiet < STALE_S
            latest = None
            if ev:
                ws = wordings(ev[-1]["key"])
                latest = ws[(ev[-1]["pick"] + (int(quiet // ROTATE_S) if live else 0)) % len(ws)]
            return {"active": live, "turn_id": t["turn_id"], "latest": latest, "draft": t.get("draft", "") if live else "",
                    "events": [{k: e[k] for k in ("seq", "step", "text")} for e in ev if e["seq"] > after]}
