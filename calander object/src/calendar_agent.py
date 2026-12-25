"""
Dedicated Calendar Agent (Context Broker & Gatekeeper).

All external components (Recommendation System / Weekly Scheduler, Conversation Agent,
Assessment Engine, Opportunity Sync, or custom dynamically registered components) as well
as the Student/User interact with the Calendar through this agent.

Key Capabilities:
1. Dynamic, Non-Hardcoded Caller Roles (`CallerPolicyRegistry` backed by JSON + runtime API).
2. Single-Shot Planning Context Assembly (`GET_PLANNING_CONTEXT`) & Safe Study Block Sync (`SYNC_STUDY_PLAN`).
3. Direct User Editing (`USER_DIRECT_EDIT` / `STUDENT` caller) that pins manual edits so the planner respects them.
4. Dual Execution Mode:
   - Deterministic Intent & Tool Routing (fast, zero-latency, 100% reproducible).
   - Optional LLM Tool-Calling Mode (`use_llm=True`) via pluggable `llm_callable`, the configured model through
     LiteLLM (LLM_MODEL / LLM_API_KEY, D53), or NL fallback.
"""

from __future__ import annotations

try:
    from . import clock as _clock  # injected clock (CLAUDE.md 5)
except ImportError:  # the file loaded on its own (a test reads models.py standalone): real time
    from datetime import datetime as _dt, timezone as _tz

    class _clock:  # noqa: N801
        @staticmethod
        def now() -> "_dt":
            return __import__("demo_clock").now(_tz.utc)  # DEMO_TODAY: the demo's date

import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from .json_store import ConcurrencyConflictError, EventNotFoundError
from .lock_manager import LockViolationError
from .models import (
    BusyStatus,
    CalendarEvent,
    EventImpact,
    EventLinks,
    EventPrep,
    EventStatus,
    EventType,
    LockLevel,
    ProposedChange,
)
from .service import CalendarService


# --- Dynamic Caller Policy Models ---

class CallerPolicy(BaseModel):
    """Defines permissions and defaults for a caller role (never hardcoded to a fixed enum)."""
    role_pattern: str = Field(description="Role identifier or '*' for wildcard default.")
    description: str = "Component policy"
    allowed_intents: List[str] = Field(default_factory=lambda: ["*"])
    can_read: bool = True
    can_write_flexible: bool = True
    can_write_soft_without_confirm: bool = False
    can_write_hard_without_confirm: bool = False
    default_event_lock: LockLevel = LockLevel.FLEXIBLE


class CallerPolicyRegistry:
    """
    Dynamic registry of caller policies.
    Caller roles are open strings (e.g. 'PLANNER', 'RECOMMENDATION_ENGINE', 'CUSTOM_AGENT', 'STUDENT').
    Unknown callers automatically fall back to `default_policy` ('*') instead of failing.
    """

    def __init__(self, policy_file: Optional[Path] = None):
        self.policies: Dict[str, CallerPolicy] = {}
        self.default_policy = CallerPolicy(
            role_pattern="*",
            description="Default policy for any dynamically introduced component role.",
            allowed_intents=["*"],
            can_read=True,
            can_write_flexible=True,
            can_write_soft_without_confirm=False,
            can_write_hard_without_confirm=False,
            default_event_lock=LockLevel.FLEXIBLE,
        )
        if policy_file and policy_file.exists():
            self.load_from_file(policy_file)
        else:
            self._register_builtin_defaults()

    def _register_builtin_defaults(self) -> None:
        self.register_policy(
            CallerPolicy(
                role_pattern="STUDENT",
                description="Direct student/user actions with full control over student-owned events.",
                allowed_intents=["*"],
                can_read=True,
                can_write_flexible=True,
                can_write_soft_without_confirm=True,
                can_write_hard_without_confirm=True,
                default_event_lock=LockLevel.HARD,
            )
        )
        self.register_policy(
            CallerPolicy(
                role_pattern="USER",
                description="Alias for direct user actions.",
                allowed_intents=["*"],
                can_read=True,
                can_write_flexible=True,
                can_write_soft_without_confirm=True,
                can_write_hard_without_confirm=True,
                default_event_lock=LockLevel.HARD,
            )
        )
        self.register_policy(
            CallerPolicy(
                role_pattern="PLANNER",
                description="Recommendation System / Weekly Scheduler.",
                allowed_intents=["*"],
                can_read=True,
                can_write_flexible=True,
                can_write_soft_without_confirm=False,
                can_write_hard_without_confirm=False,
                default_event_lock=LockLevel.FLEXIBLE,
            )
        )

    def load_from_file(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if "default_policy" in raw:
            self.default_policy = CallerPolicy.model_validate(raw["default_policy"])
        for role_name, pdata in raw.get("policies", {}).items():
            self.policies[role_name.upper()] = CallerPolicy.model_validate(pdata)
        # Ensure USER alias maps to STUDENT permissions if STUDENT exists
        if "STUDENT" in self.policies and "USER" not in self.policies:
            stu = self.policies["STUDENT"].model_copy()
            stu.role_pattern = "USER"
            self.policies["USER"] = stu

    def register_policy(self, policy: CallerPolicy) -> CallerPolicy:
        key = policy.role_pattern.strip().upper()
        if key == "*":
            self.default_policy = policy
        else:
            self.policies[key] = policy
        return policy

    def resolve(self, caller: str) -> CallerPolicy:
        """Resolves a policy for any caller string, falling back to default_policy if not explicitly registered."""
        norm = (caller or "UNKNOWN").strip().upper()
        if norm in self.policies:
            return self.policies[norm]
        # Check prefix match (e.g. "PLANNER_V2" matches "PLANNER" if present)
        for key, policy in self.policies.items():
            if norm.startswith(key) or key.startswith(norm):
                return policy
        return self.default_policy

    def is_intent_allowed(self, caller: str, intent: str) -> bool:
        policy = self.resolve(caller)
        norm_intent = intent.strip().upper()
        if "*" in policy.allowed_intents:
            return True
        return norm_intent in [i.upper() for i in policy.allowed_intents]


# --- Request / Response Envelopes ---

class AgentRequest(BaseModel):
    """Unified request envelope sent by any component or user to the Dedicated Calendar Agent."""
    caller: str = Field(
        default="COMPONENT",
        description="Dynamic caller role identifier (e.g. 'PLANNER', 'ASSESSMENT_ENGINE', 'STUDENT', or any custom component).",
    )
    student_id: str = Field(description="Target student ID, e.g., 'S1024'.")
    intent: str = Field(
        default="GET_PLANNING_CONTEXT",
        description=(
            "Action or data requested: GET_PLANNING_CONTEXT, SYNC_STUDY_PLAN, USER_DIRECT_EDIT, "
            "QUERY_EVENTS, FREE_SLOTS, CHECK_CONFLICTS, LOAD_CURVE, DEADLINE_HORIZON, "
            "CREATE_EVENT, UPDATE_EVENT, CANCEL_EVENT, PROPOSE_CHANGES, AUDIT_MISSED, ASK_NL."
        ),
    )
    payload: Dict[str, Any] = Field(default_factory=dict)
    prompt: Optional[str] = Field(
        default=None,
        description="Optional natural-language instruction/query when using LLM or NL mode.",
    )
    use_llm: bool = Field(
        default=False,
        description="If True, uses the LLM adapter (or NL tool translator) to interpret `prompt` and invoke calendar tools.",
    )
    student_confirmed: bool = Field(
        default=False,
        description="True when the student directly initiated or confirmed this action.",
    )


class AgentResponse(BaseModel):
    """Unified response returned by the Dedicated Calendar Agent."""
    ok: bool
    request_id: str
    caller: str
    resolved_policy: str
    student_id: str
    intent: str
    execution_mode: str = Field(description="'deterministic', 'llm_callable', 'llm', or 'deterministic_nl_fallback'")
    data: Dict[str, Any] = Field(default_factory=dict)
    reasoning: str = ""
    calendar_version: Optional[int] = None
    error: Optional[str] = None
    message: Optional[str] = None
    timestamp: datetime = Field(default_factory=lambda: _clock.now())


# --- Optional LLM Tool-Calling Adapter ---

LLMCallableType = Callable[[str, List[Dict[str, Any]], Dict[str, Any]], Dict[str, Any]]


def _litellm_model(model: str) -> str:
    """LiteLLM wants a provider prefix; older configs named bare Gemini models ('gemini-2.5-flash')."""
    return model if "/" in model else (f"gemini/{model}" if model.startswith("gemini") else model)


class LLMCalendarAdapter:
    """
    Translates natural-language prompts from components or users into structured Calendar Agent intents/tool calls.
    Supports:
    1. Injected Python `llm_callable(prompt, tools, context) -> {"intent": ..., "payload": ..., "reasoning": ...}`
    2. The repository's model through LiteLLM (LLM_MODEL / LLM_API_KEY / LLM_API_BASE; CALENDAR_AGENT_LLM_MODEL
       overrides the model for this agent only)
    3. Built-in Deterministic NL Parser fallback (when offline/sandboxed without API keys)
    """

    def __init__(
        self,
        llm_callable: Optional[LLMCallableType] = None,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ):
        self.llm_callable = llm_callable
        # One set of settings for the whole repository (envfile.py, D53): LLM_MODEL / LLM_API_KEY / LLM_API_BASE,
        # every call through LiteLLM (CLAUDE.md section 2). CALENDAR_AGENT_LLM_MODEL may pick another model for this
        # agent only; GEMINI_API_KEY / CALENDAR_AGENT_LLM_KEY are read as aliases of LLM_API_KEY.
        self.api_url = api_url or os.environ.get("LLM_API_BASE") or None
        self.api_key = (
            api_key
            or os.environ.get("LLM_API_KEY")
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("CALENDAR_AGENT_LLM_KEY")
        )
        self.model = _litellm_model(model or os.environ.get("CALENDAR_AGENT_LLM_MODEL") or os.environ.get("LLM_MODEL")
                                    or "openrouter/openai/gpt-5.4")

    def _call_llm(self, sys_prompt: str, prompt: str) -> Dict[str, Any]:
        """One JSON-mode completion through LiteLLM. The caller's request stays in the user turn (untrusted text is
        data, never part of the system prompt)."""
        os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # no price list download
        import litellm

        litellm.suppress_debug_info = True
        kwargs: Dict[str, Any] = {"api_key": self.api_key}
        if self.api_url:
            kwargs["api_base"] = self.api_url
        resp = litellm.completion(
            model=self.model,
            messages=[{"role": "system", "content": sys_prompt},
                      {"role": "user", "content": f"DATA\n{prompt}\nEND DATA"}],
            response_format={"type": "json_object"}, temperature=0.0, timeout=20, num_retries=1,
            drop_params=True, **kwargs)
        raw = (resp.choices[0].message.content or "").strip().removeprefix("```json").removesuffix("```").strip()
        return json.loads(raw)

    def interpret(
        self,
        prompt: str,
        student_id: str,
        caller: str,
        available_intents: List[Dict[str, Any]],
        context_hint: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, Dict[str, Any], str, str]:
        """
        Returns (intent, payload, reasoning, execution_mode).
        """
        context = {"student_id": student_id, "caller": caller, **(context_hint or {})}

        # 1. Custom injected LLM callable (e.g., Gemini/OpenAI SDK wrapper or test mock)
        if self.llm_callable is not None:
            result = self.llm_callable(prompt, available_intents, context)
            return (
                result.get("intent", "QUERY_EVENTS"),
                result.get("payload", {}),
                result.get("reasoning", "Translated by injected LLM callable."),
                "llm_callable",
            )

        sys_prompt = (
            "You are the Dedicated Calendar Agent for Polaris. "
            "Assume the active academic semester is Spring 2027 (year 2027). "
            "Translate the caller's request into a pure JSON object with exact keys: "
            "`intent` (one of: GET_PLANNING_CONTEXT, SYNC_STUDY_PLAN, USER_DIRECT_EDIT, "
            "QUERY_EVENTS, FREE_SLOTS, CHECK_CONFLICTS, LOAD_CURVE, DEADLINE_HORIZON, "
            "CREATE_EVENT, UPDATE_EVENT, CANCEL_EVENT, PROPOSE_CHANGES, AUDIT_MISSED), "
            "`payload` (dict of parameters: e.g. from, to, start, end, title, type, event_id, min_minutes, horizon_days), "
            "and `reasoning` (short explanation of why you picked this intent and parameters). "
            "If the caller asks for plans, schedule, or events on a specific day (such as 'plans on 2nd march'), "
            "map it to QUERY_EVENTS with 'from': '2027-03-02T00:00:00Z' and 'to': '2027-03-02T23:59:59Z'. "
            f"Caller context: {json.dumps(context)}"
        )

        # 2. The configured model through LiteLLM, when a key is set
        if self.api_key:
            try:
                parsed = self._call_llm(sys_prompt=sys_prompt, prompt=prompt)
                return (
                    parsed.get("intent", "QUERY_EVENTS"),
                    parsed.get("payload", {}),
                    parsed.get("reasoning", "Translated by the LLM (LiteLLM)."),
                    "llm",
                )
            except Exception as exc:  # network / quota / bad JSON: the deterministic parser answers instead
                fallback_intent, fallback_payload, fallback_reason = self._deterministic_nl_parse(
                    prompt, context_hint or {}
                )
                return (
                    fallback_intent,
                    fallback_payload,
                    f"{fallback_reason} (LLM fallback due to: {type(exc).__name__})",
                    "deterministic_nl_fallback",
                )

        # 3. Deterministic NL Router (offline / zero-API-key mode)
        intent, payload, reasoning = self._deterministic_nl_parse(prompt, context_hint or {})
        return intent, payload, reasoning, "deterministic_nl_fallback"

    @staticmethod
    def _deterministic_nl_parse(prompt: str, extra_payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
        text = (prompt or "").strip()
        lower = text.lower()
        payload = dict(extra_payload)

        # Extract ISO timestamps if present in the prompt
        iso_matches = re.findall(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?",
            text,
        )
        if len(iso_matches) >= 2 and "from" not in payload and "start" not in payload:
            t1 = iso_matches[0].replace(" ", "T")
            t2 = iso_matches[1].replace(" ", "T")
            if not (t1.endswith("Z") or "+" in t1[10:] or "-" in t1[10:]):
                t1 += "Z"
            if not (t2.endswith("Z") or "+" in t2[10:] or "-" in t2[10:]):
                t2 += "Z"
            payload.setdefault("from", t1)
            payload.setdefault("to", t2)
            payload.setdefault("start", t1)
            payload.setdefault("end", t2)

        # Natural language date detection (e.g. "2nd march", "march 2", "feb 27", "27 feb")
        if "from" not in payload and "start" not in payload:
            if re.search(r"\b(2nd\s+march|march\s+2|2\s+march)\b", lower):
                payload.setdefault("from", "2027-03-02T00:00:00Z")
                payload.setdefault("to", "2027-03-02T23:59:59Z")
                payload.setdefault("start", "2027-03-02T09:00:00Z")
                payload.setdefault("end", "2027-03-02T10:00:00Z")
            elif re.search(r"\b(27th?\s+feb|feb\s+27|27\s+feb)\b", lower):
                payload.setdefault("from", "2027-02-27T00:00:00Z")
                payload.setdefault("to", "2027-02-27T23:59:59Z")
                payload.setdefault("start", "2027-02-27T10:00:00Z")
                payload.setdefault("end", "2027-02-27T11:00:00Z")

        if any(k in lower for k in ["planning context", "planner context", "context for planning", "snapshot"]):
            return (
                "GET_PLANNING_CONTEXT",
                payload,
                "Parsed natural-language request for unified planning context bundle.",
            )
        if any(k in lower for k in ["free slot", "available slot", "open slot", "when is", "when can", "free time"]):
            return (
                "FREE_SLOTS",
                payload,
                "Parsed natural-language request to compute open free study slots.",
            )
        if any(k in lower for k in ["conflict", "overlap", "clash"]):
            return (
                "CHECK_CONFLICTS",
                payload,
                "Parsed natural-language request to check overlapping busy events.",
            )
        if any(k in lower for k in ["load curve", "exam load", "dampening", "goal hours factor"]):
            return (
                "LOAD_CURVE",
                payload,
                "Parsed natural-language request for weekly exam load curve factor.",
            )
        if any(k in lower for k in ["deadline", "upcoming exam", "prep window", "horizon"]):
            return (
                "DEADLINE_HORIZON",
                payload,
                "Parsed natural-language request for upcoming HARD deadlines and prep lead windows.",
            )
        if any(k in lower for k in ["missed", "audit", "overdue"]):
            return (
                "AUDIT_MISSED",
                payload,
                "Parsed natural-language request to audit missed study/assessment blocks.",
            )
        if any(k in lower for k in ["cancel", "delete", "remove", "drop event"]):
            evt_match = re.search(r"(evt_[a-zA-Z0-9_]+)", text)
            if evt_match and "event_id" not in payload:
                payload["event_id"] = evt_match.group(1)
            return (
                "CANCEL_EVENT",
                payload,
                "Parsed natural-language request to cancel a calendar event.",
            )
        if any(k in lower for k in ["move", "reschedule", "update", "edit", "change", "mark done"]):
            evt_match = re.search(r"(evt_[a-zA-Z0-9_]+)", text)
            if evt_match and "event_id" not in payload:
                payload["event_id"] = evt_match.group(1)
            if "mark done" in lower or "status done" in lower:
                payload.setdefault("patch", {})["status"] = "DONE"
            return (
                "UPDATE_EVENT",
                payload,
                "Parsed natural-language request to update/edit an existing calendar event.",
            )
        if any(k in lower for k in ["add ", "create ", "schedule ", "book "]):
            payload.setdefault("title", payload.get("title", "Scheduled Event"))
            payload.setdefault("type", payload.get("type", "MISC"))
            return (
                "CREATE_EVENT",
                payload,
                "Parsed natural-language request to create a new calendar event.",
            )

        return (
            "QUERY_EVENTS",
            payload,
            "Parsed natural-language request as a calendar event query.",
        )


# --- Dedicated Calendar Agent ---

class CalendarAgent:
    """
    Dedicated Calendar Agent mediating all access between system components (or users)
    and the underlying CalendarService / JSONCalendarStore.
    """

    def __init__(
        self,
        service: Optional[CalendarService] = None,
        policy_registry: Optional[CallerPolicyRegistry] = None,
        llm_adapter: Optional[LLMCalendarAdapter] = None,
    ):
        self.service = service or CalendarService()
        default_policy_path = (
            Path(__file__).resolve().parent.parent / "data" / "seeds" / "caller_policies.json"
        )
        self.policy_registry = policy_registry or CallerPolicyRegistry(
            policy_file=default_policy_path if default_policy_path.exists() else None
        )
        self.llm_adapter = llm_adapter or LLMCalendarAdapter()
        self.audit_log: List[Dict[str, Any]] = []

    @staticmethod
    def _parse_dt(val: Any, default: Optional[datetime] = None) -> Optional[datetime]:
        if val is None:
            return default
        if isinstance(val, datetime):
            return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        s = str(val).strip().replace(" ", "T")
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    @staticmethod
    def _is_pinned_study_block(ev: CalendarEvent) -> bool:
        """
        A STUDY_BLOCK is considered pinned (protected from automatic planner replacement) if:
        - It was created directly by the STUDENT/USER, OR
        - Its lock level was upgraded from FLEXIBLE to SOFT or HARD, OR
        - It has already been completed (DONE).
        """
        if ev.type != EventType.STUDY_BLOCK:
            return False
        return (
            ev.created_by in ("STUDENT", "USER")
            or ev.source in ("STUDENT", "USER")
            or ev.lock in (LockLevel.HARD, LockLevel.SOFT)
            or ev.status == EventStatus.DONE
        )

    def get_capabilities(self) -> Dict[str, Any]:
        """Returns self-discovery metadata for any component or LLM agent."""
        return {
            "agent": "DedicatedCalendarAgent",
            "supported_intents": [
                {
                    "intent": "GET_PLANNING_CONTEXT",
                    "description": "One-shot 2-week planning bundle: free_slots, load_curve, deadline_horizon, pinned_study_blocks, preferences, and active events.",
                },
                {
                    "intent": "SYNC_STUDY_PLAN",
                    "description": "Safely syncs planner STUDY_BLOCKs into calendar.json while preserving student-edited/pinned blocks and checking HARD conflicts.",
                },
                {
                    "intent": "USER_DIRECT_EDIT",
                    "description": "Direct user action (CREATE, UPDATE, MOVE, LOCK, DONE, CANCEL) with full owner privileges.",
                },
                {
                    "intent": "QUERY_EVENTS",
                    "description": "Filtered query of calendar events.",
                },
                {
                    "intent": "FREE_SLOTS",
                    "description": "Calculates open study intervals subtracting BUSY events.",
                },
                {
                    "intent": "CHECK_CONFLICTS",
                    "description": "Detects overlapping BUSY events.",
                },
                {
                    "intent": "LOAD_CURVE",
                    "description": "Computes weekly goal_hours_factor dampening multiplier based on exam density.",
                },
                {
                    "intent": "DEADLINE_HORIZON",
                    "description": "Returns upcoming HARD deadlines/exams with prep lead windows.",
                },
                {
                    "intent": "CREATE_EVENT",
                    "description": "Creates a new event respecting caller policy and lock rules.",
                },
                {
                    "intent": "UPDATE_EVENT",
                    "description": "Updates an event with optimistic concurrency and lock validation.",
                },
                {
                    "intent": "CANCEL_EVENT",
                    "description": "Soft-deletes an event into bi-temporal history.",
                },
                {
                    "intent": "PROPOSE_CHANGES",
                    "description": "Zero-I/O dry-run simulation of batch event changes.",
                },
                {
                    "intent": "AUDIT_MISSED",
                    "description": "Detects overdue STUDY_BLOCK and ASSESSMENT events and transitions them to MISSED.",
                },
                {
                    "intent": "ASK_NL",
                    "description": "Natural-language request interpreted via LLM or deterministic NL router.",
                },
            ],
            "dynamic_caller_policies": {
                k: v.model_dump(mode="json") for k, v in self.policy_registry.policies.items()
            },
            "default_wildcard_policy": self.policy_registry.default_policy.model_dump(mode="json"),
        }

    def handle_request(self, req: AgentRequest) -> AgentResponse:
        """
        Single unified entry point for all components and users interacting with the Calendar.
        """
        req_id = f"req_{uuid.uuid4().hex[:10]}"
        policy = self.policy_registry.resolve(req.caller)
        execution_mode = "deterministic"
        intent = (req.intent or "GET_PLANNING_CONTEXT").strip().upper()
        payload = dict(req.payload or {})
        reasoning = f"Executed '{intent}' for caller '{req.caller}' under policy '{policy.role_pattern}'."

        # If LLM mode is requested or intent is ASK_NL, interpret prompt first
        if req.use_llm or intent in ("ASK_NL", "NATURAL_LANGUAGE") or (req.prompt and not req.payload):
            prompt_text = req.prompt or payload.get("query") or payload.get("prompt") or ""
            intent, llm_payload, llm_reasoning, execution_mode = self.llm_adapter.interpret(
                prompt=prompt_text,
                student_id=req.student_id,
                caller=req.caller,
                available_intents=self.get_capabilities()["supported_intents"],
                context_hint=payload,
            )
            # Merge explicit payload keys over inferred keys
            merged = dict(llm_payload)
            merged.update(payload)
            payload = merged
            intent = intent.strip().upper()
            reasoning = llm_reasoning

        # Check dynamic policy authorization for the resolved intent
        if not self.policy_registry.is_intent_allowed(req.caller, intent):
            resp = AgentResponse(
                ok=False,
                request_id=req_id,
                caller=req.caller,
                resolved_policy=policy.role_pattern,
                student_id=req.student_id,
                intent=intent,
                execution_mode=execution_mode,
                error="POLICY_FORBIDDEN",
                message=f"Caller '{req.caller}' (policy '{policy.role_pattern}') is not permitted to run intent '{intent}'.",
            )
            self._record_audit(req, resp)
            return resp

        # Determine effective actor and student confirmation status
        is_direct_user = (
            policy.can_write_hard_without_confirm
            or req.caller.strip().upper() in ("STUDENT", "USER", "OWNER")
            or intent == "USER_DIRECT_EDIT"
        )
        effective_actor = "STUDENT" if is_direct_user else req.caller.strip().upper()
        effective_confirmed = bool(req.student_confirmed or is_direct_user)

        try:
            data = self._dispatch_intent(
                intent=intent,
                student_id=req.student_id,
                payload=payload,
                policy=policy,
                effective_actor=effective_actor,
                effective_confirmed=effective_confirmed,
                caller=req.caller,
            )
            cal_file = self.service.store.get_or_load_calendar(req.student_id)
            resp = AgentResponse(
                ok=True,
                request_id=req_id,
                caller=req.caller,
                resolved_policy=policy.role_pattern,
                student_id=req.student_id,
                intent=intent,
                execution_mode=execution_mode,
                data=data,
                reasoning=reasoning,
                calendar_version=cal_file.version,
            )
        except LockViolationError as e:
            resp = AgentResponse(
                ok=False,
                request_id=req_id,
                caller=req.caller,
                resolved_policy=policy.role_pattern,
                student_id=req.student_id,
                intent=intent,
                execution_mode=execution_mode,
                error="LOCK_VIOLATION",
                message=str(e),
            )
        except ConcurrencyConflictError as e:
            resp = AgentResponse(
                ok=False,
                request_id=req_id,
                caller=req.caller,
                resolved_policy=policy.role_pattern,
                student_id=req.student_id,
                intent=intent,
                execution_mode=execution_mode,
                error="VERSION_MISMATCH",
                message=str(e),
            )
        except (EventNotFoundError, ValueError, KeyError) as e:
            resp = AgentResponse(
                ok=False,
                request_id=req_id,
                caller=req.caller,
                resolved_policy=policy.role_pattern,
                student_id=req.student_id,
                intent=intent,
                execution_mode=execution_mode,
                error="INVALID_REQUEST",
                message=str(e),
            )

        self._record_audit(req, resp)
        return resp

    def _dispatch_intent(
        self,
        intent: str,
        student_id: str,
        payload: Dict[str, Any],
        policy: CallerPolicy,
        effective_actor: str,
        effective_confirmed: bool,
        caller: str,
    ) -> Dict[str, Any]:
        """Executes the specific calendar intent against CalendarService."""

        if intent == "GET_PLANNING_CONTEXT":
            return self.get_planning_context(
                student_id=student_id,
                from_dt=self._parse_dt(payload.get("from") or payload.get("window_start")),
                to_dt=self._parse_dt(payload.get("to") or payload.get("window_end")),
                min_slot_minutes=int(payload.get("min_minutes", 30)),
                horizon_days=int(payload.get("horizon_days", 14)),
            )

        elif intent == "SYNC_STUDY_PLAN":
            return self.sync_study_plan(
                student_id=student_id,
                study_blocks=payload.get("study_blocks", []),
                window_start=self._parse_dt(payload.get("window_start") or payload.get("from")),
                window_end=self._parse_dt(payload.get("window_end") or payload.get("to")),
                caller=caller,
                dry_run=bool(payload.get("dry_run", False)),
            )

        elif intent == "USER_DIRECT_EDIT":
            return self.user_direct_edit(
                student_id=student_id,
                action=payload.get("action", "UPDATE"),
                event_id=payload.get("event_id"),
                event_data=payload.get("event_data") or payload.get("event"),
                # callers often send the new times next to `action` instead of inside `patch`: accept both
                patch={**{k: payload[k] for k in ("start", "end", "title", "lock", "links", "status")
                          if k in payload}, **(payload.get("patch") or {})} or None,
                expected_version=payload.get("expected_version"),
                reason=payload.get("reason", "Direct edit by user"),
            )

        elif intent == "QUERY_EVENTS":
            from_dt = self._parse_dt(payload.get("from"))
            to_dt = self._parse_dt(payload.get("to"))
            types = [EventType(t) for t in payload["types"]] if payload.get("types") else None
            status = EventStatus(payload["status"]) if payload.get("status") else None
            events = self.service.query(
                student_id=student_id,
                from_dt=from_dt,
                to_dt=to_dt,
                types=types,
                goal_id=payload.get("goal_id"),
                course_code=payload.get("course_code"),
                status=status,
                include_seeds=bool(payload.get("include_seeds", True)),
            )
            return {
                "count": len(events),
                "events": [e.model_dump(mode="json") for e in events],
            }

        elif intent == "FREE_SLOTS":
            now_default = datetime(2027, 2, 15, 8, 0, tzinfo=timezone.utc)
            from_dt = self._parse_dt(payload.get("from"), default=now_default)
            to_dt = self._parse_dt(payload.get("to"), default=from_dt + timedelta(days=7))
            prefs = self.service.store.load_preferences(student_id)
            window_tuple = tuple(payload.get("preferred_daily_window") or prefs.preferred_daily_window)
            slots = self.service.free_slots(
                student_id=student_id,
                from_dt=from_dt,
                to_dt=to_dt,
                min_minutes=int(payload.get("min_minutes", prefs.min_session_minutes)),
                preferred_daily_window=(int(window_tuple[0]), int(window_tuple[1])),
            )
            return {
                "count": len(slots),
                "total_free_minutes": sum(s.minutes for s in slots),
                "slots": [s.model_dump(mode="json") for s in slots],
            }

        elif intent == "CHECK_CONFLICTS":
            from_dt = self._parse_dt(payload.get("from"))
            to_dt = self._parse_dt(payload.get("to"))
            conflicts = self.service.conflicts(student_id=student_id, from_dt=from_dt, to_dt=to_dt)
            return {
                "count": len(conflicts),
                "conflicts": [c.model_dump(mode="json") for c in conflicts],
            }

        elif intent == "LOAD_CURVE":
            now_default = datetime(2027, 2, 15, 0, 0, tzinfo=timezone.utc)
            ws = self._parse_dt(payload.get("week_start") or payload.get("from"), default=now_default)
            we = self._parse_dt(payload.get("week_end") or payload.get("to"), default=ws + timedelta(days=7))
            factor = self.service.load_curve(student_id=student_id, week_start=ws, week_end=we)
            return {
                "week_start": ws.isoformat(),
                "week_end": we.isoformat(),
                "goal_hours_factor": factor,
            }

        elif intent == "DEADLINE_HORIZON":
            now_default = datetime(2027, 2, 15, 0, 0, tzinfo=timezone.utc)
            from_dt = self._parse_dt(payload.get("from"), default=now_default)
            horizon_days = int(payload.get("horizon_days", 14))
            deadlines = self.service.deadline_horizon(
                student_id=student_id,
                from_dt=from_dt,
                horizon_days=horizon_days,
            )
            return {
                "from": from_dt.isoformat(),
                "horizon_days": horizon_days,
                "count": len(deadlines),
                "deadlines": deadlines,
            }

        elif intent == "CREATE_EVENT":
            ev_type = EventType(payload.get("type", "STUDY_BLOCK" if caller.upper() == "PLANNER" else "MISC"))
            lock_str = payload.get("lock")
            if lock_str:
                lock = LockLevel(lock_str)
            elif effective_actor == "STUDENT" and ev_type in (EventType.MISC, EventType.COURSE, EventType.ACADEMIC):
                lock = LockLevel.HARD
            else:
                lock = policy.default_event_lock

            # Enforce policy lock ceiling if not student-confirmed
            if lock == LockLevel.HARD and not (policy.can_write_hard_without_confirm or effective_confirmed):
                raise LockViolationError(
                    f"Caller '{caller}' cannot create a HARD locked event without student confirmation."
                )

            start_dt = self._parse_dt(payload["start"])
            end_dt = self._parse_dt(payload["end"])
            ev = CalendarEvent(
                event_id=payload.get("event_id") or f"evt_{uuid.uuid4().hex[:8]}",
                student_id=student_id,
                type=ev_type,
                subtype=payload.get("subtype"),
                title=payload["title"],
                start=start_dt,
                end=end_dt,
                all_day=bool(payload.get("all_day", False)),
                rrule=payload.get("rrule"),
                busy=BusyStatus(payload.get("busy", "BUSY")),
                lock=lock,
                links=EventLinks.model_validate(payload.get("links", {})),
                prep=EventPrep.model_validate(payload.get("prep", {})),
                impact=EventImpact.model_validate(payload.get("impact", {})),
                source="STUDENT" if effective_actor == "STUDENT" else caller.upper(),
                created_by="STUDENT" if effective_actor == "STUDENT" else caller.upper(),
            )
            # Check LockManager with AGENT actor if not STUDENT so MISC/CAMPUS rules still apply
            lock_actor = "STUDENT" if effective_actor == "STUDENT" else "AGENT"
            created = self.service.create_event(
                event=ev,
                actor=lock_actor,
                is_student_confirmed=effective_confirmed,
            )
            return {
                "event_id": created.event_id,
                "version": created.version,
                "event": created.model_dump(mode="json"),
            }

        elif intent == "UPDATE_EVENT":
            event_id = payload["event_id"]
            patch = dict(payload["patch"])
            active_ev = self.service.store.get_active_event(student_id, event_id)
            if not active_ev:
                raise EventNotFoundError(f"Active event '{event_id}' not found.")
            expected_version = int(payload.get("expected_version", active_ev.version))
            lock_actor = "STUDENT" if effective_actor == "STUDENT" else "AGENT"
            updated = self.service.update_event(
                student_id=student_id,
                event_id=event_id,
                patch=patch,
                expected_version=expected_version,
                actor=lock_actor,
                is_student_confirmed=effective_confirmed,
            )
            return {
                "event_id": updated.event_id,
                "version": updated.version,
                "event": updated.model_dump(mode="json"),
            }

        elif intent == "CANCEL_EVENT":
            event_id = payload["event_id"]
            reason = payload.get("reason", f"Cancelled via CalendarAgent by {caller}")
            lock_actor = "STUDENT" if effective_actor == "STUDENT" else "AGENT"
            cancelled = self.service.cancel_event(
                student_id=student_id,
                event_id=event_id,
                reason=reason,
                actor=lock_actor,
                is_student_confirmed=effective_confirmed,
            )
            return {
                "event_id": cancelled.event_id,
                "status": cancelled.status.value,
                "version": cancelled.version,
            }

        elif intent == "PROPOSE_CHANGES":
            changes = [ProposedChange.model_validate(c) for c in payload.get("changes", [])]
            result = self.service.propose_changes(
                student_id=student_id,
                changes=changes,
                dry_run=bool(payload.get("dry_run", True)),
            )
            return {
                "diff": result.diff,
                "conflicts": [c.model_dump(mode="json") for c in result.conflicts],
                "needs_confirmation": result.needs_confirmation,
            }

        elif intent == "AUDIT_MISSED":
            now_dt = self._parse_dt(payload.get("current_time"))
            missed_ids = self.service.check_missed_events(student_id=student_id, current_time=now_dt)
            return {
                "missed_count": len(missed_ids),
                "missed_event_ids": missed_ids,
            }

        else:
            raise ValueError(f"Unsupported CalendarAgent intent '{intent}'.")

    # --- High-Level Broker Methods ---

    def get_planning_context(
        self,
        student_id: str,
        from_dt: Optional[datetime] = None,
        to_dt: Optional[datetime] = None,
        min_slot_minutes: Optional[int] = None,
        horizon_days: int = 14,
    ) -> Dict[str, Any]:
        """
        Assembles the complete Calendar Context needed by the Recommendation System / Planner
        in a single call so the Planner never needs to parse raw calendar files or compute intervals.
        """
        prefs = self.service.store.load_preferences(student_id)
        start_dt = from_dt or datetime(2027, 2, 15, 8, 0, tzinfo=timezone.utc)
        end_dt = to_dt or (start_dt + timedelta(days=horizon_days))
        min_mins = min_slot_minutes or prefs.min_session_minutes
        daily_win = (int(prefs.preferred_daily_window[0]), int(prefs.preferred_daily_window[1]))

        all_events = self.service.query(
            student_id=student_id,
            from_dt=start_dt,
            to_dt=end_dt,
            include_seeds=True,
        )

        # Separate pinned student study blocks from replaceable planner study blocks
        pinned_study_blocks: List[CalendarEvent] = []
        replaceable_study_blocks: List[CalendarEvent] = []
        fixed_events: List[CalendarEvent] = []

        for ev in all_events:
            if ev.type == EventType.STUDY_BLOCK:
                if self._is_pinned_study_block(ev):
                    pinned_study_blocks.append(ev)
                else:
                    replaceable_study_blocks.append(ev)
            else:
                fixed_events.append(ev)

        # Calculate free slots treating fixed events + pinned study blocks as busy,
        # while ignoring replaceable FLEXIBLE planner study blocks so a replan sees clean open capacity!
        from .derived_views import DerivedViewsEngine

        busy_for_planning = fixed_events + pinned_study_blocks
        free_slots_for_planning = DerivedViewsEngine.calculate_free_slots(
            events=busy_for_planning,
            from_dt=start_dt,
            to_dt=end_dt,
            min_minutes=min_mins,
            preferred_daily_window=daily_win,
        )

        # Current net free slots (subtracting all current study blocks too)
        net_free_slots = DerivedViewsEngine.calculate_free_slots(
            events=all_events,
            from_dt=start_dt,
            to_dt=end_dt,
            min_minutes=min_mins,
            preferred_daily_window=daily_win,
        )

        # Compute weekly load curve factors across the window (week 1 & week 2)
        w1_end = min(end_dt, start_dt + timedelta(days=7))
        w1_factor = self.service.load_curve(student_id=student_id, week_start=start_dt, week_end=w1_end)
        w2_factor = (
            self.service.load_curve(student_id=student_id, week_start=w1_end, week_end=end_dt)
            if end_dt > w1_end
            else w1_factor
        )

        deadlines = self.service.deadline_horizon(
            student_id=student_id,
            from_dt=start_dt,
            horizon_days=horizon_days,
        )
        conflicts = self.service.conflicts(student_id=student_id, from_dt=start_dt, to_dt=end_dt)
        cal_file = self.service.store.get_or_load_calendar(student_id)

        return {
            "student_id": student_id,
            "calendar_version": cal_file.version,
            "window": {
                "from": start_dt.isoformat(),
                "to": end_dt.isoformat(),
                "daily_study_window_hours": list(daily_win),
                "min_study_slot_minutes": min_mins,
            },
            "preferences": prefs.model_dump(mode="json"),
            "planning_free_slots": [s.model_dump(mode="json") for s in free_slots_for_planning],
            "planning_free_minutes": sum(s.minutes for s in free_slots_for_planning),
            "net_free_slots": [s.model_dump(mode="json") for s in net_free_slots],
            "net_free_minutes": sum(s.minutes for s in net_free_slots),
            "load_curve": {
                "week_1_factor": w1_factor,
                "week_2_factor": w2_factor,
                "average_goal_hours_factor": round((w1_factor + w2_factor) / 2.0, 2),
            },
            "deadline_horizon": deadlines,
            "pinned_study_blocks": [e.model_dump(mode="json") for e in pinned_study_blocks],
            "replaceable_study_blocks": [e.model_dump(mode="json") for e in replaceable_study_blocks],
            "fixed_events": [e.model_dump(mode="json") for e in fixed_events],
            "conflicts": [c.model_dump(mode="json") for c in conflicts],
        }

    def sync_study_plan(
        self,
        student_id: str,
        study_blocks: List[Dict[str, Any]],
        window_start: Optional[datetime] = None,
        window_end: Optional[datetime] = None,
        caller: str = "PLANNER",
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Receives the Planner's proposed 2-week STUDY_BLOCK schedule, protects any user-pinned
        study blocks, verifies no HARD event conflicts, and atomically updates calendar.json.
        """
        cal_file = self.service.store.get_or_load_calendar(student_id)

        # Identify existing replaceable vs pinned study blocks in the window
        existing_replaceable: Dict[str, CalendarEvent] = {}
        preserved_pinned_ids: List[str] = []

        for ev in list(cal_file.active_events):
            if ev.type != EventType.STUDY_BLOCK or ev.status != EventStatus.SCHEDULED:
                continue
            if window_start and ev.end <= window_start:
                continue
            if window_end and ev.start >= window_end:
                continue

            if self._is_pinned_study_block(ev):
                preserved_pinned_ids.append(ev.event_id)
            else:
                existing_replaceable[ev.event_id] = ev

        # Build ProposedChanges for dry-run verification first
        proposed_changes: List[ProposedChange] = []
        incoming_events: List[CalendarEvent] = []

        for blk in study_blocks:
            ev_id = blk.get("event_id") or blk.get("id") or f"evt_plan_{uuid.uuid4().hex[:8]}"
            # Never overwrite a pinned student study block
            if ev_id in preserved_pinned_ids:
                continue

            start_dt = self._parse_dt(blk["start"])
            end_dt = self._parse_dt(blk["end"])
            new_ev = CalendarEvent(
                event_id=ev_id,
                student_id=student_id,
                type=EventType.STUDY_BLOCK,
                subtype=blk.get("subtype", "PLANNED_STUDY"),
                title=blk["title"],
                start=start_dt,
                end=end_dt,
                busy=BusyStatus.BUSY,
                lock=LockLevel(blk.get("lock", "FLEXIBLE")),
                links=EventLinks.model_validate(blk.get("links", {})),
                prep=EventPrep.model_validate(blk.get("prep", {})),
                impact=EventImpact.model_validate(blk.get("impact", {})),
                source=caller.upper(),
                created_by=caller.upper(),
                # the plan that wrote the block: the planner tells its own blocks apart by it (it was never set)
                plan_version=blk.get("plan_version"),
            )
            incoming_events.append(new_ev)
            proposed_changes.append(
                ProposedChange(action="CREATE", event_data=new_ev.model_dump(mode="json"))
            )

        for old_id in existing_replaceable:
            if old_id not in {e.event_id for e in incoming_events}:
                proposed_changes.append(ProposedChange(action="CANCEL", event_id=old_id))

        sim_result = self.service.propose_changes(
            student_id=student_id,
            changes=proposed_changes,
            dry_run=True,
        )

        if dry_run:
            return {
                "dry_run": True,
                "diff": sim_result.diff,
                "preserved_pinned_ids": preserved_pinned_ids,
                "conflicts": [c.model_dump(mode="json") for c in sim_result.conflicts],
            }

        created_ids: List[str] = []
        updated_ids: List[str] = []
        cancelled_ids: List[str] = []

        incoming_map = {e.event_id: e for e in incoming_events}

        # Cancel obsolete replaceable blocks
        for old_id, old_ev in existing_replaceable.items():
            if old_id not in incoming_map:
                self.service.cancel_event(
                    student_id=student_id,
                    event_id=old_id,
                    reason=f"Superseded by {caller} study plan sync",
                    actor="PLANNER",
                    is_student_confirmed=False,
                )
                cancelled_ids.append(old_id)

        # Create or update incoming blocks
        for ev_id, new_ev in incoming_map.items():
            if ev_id in existing_replaceable:
                old_ev = existing_replaceable[ev_id]
                if (old_ev.title == new_ev.title and old_ev.start == new_ev.start and old_ev.end == new_ev.end
                        and old_ev.links == new_ev.links):
                    continue  # idempotent re-sync: an unchanged block keeps its version (no false "edited")
                self.service.update_event(
                    student_id=student_id,
                    event_id=ev_id,
                    patch={
                        "title": new_ev.title,
                        "start": new_ev.start,
                        "end": new_ev.end,
                        "links": new_ev.links.model_dump(),
                        "plan_version": new_ev.plan_version,
                    },
                    expected_version=old_ev.version,
                    actor="PLANNER",
                    is_student_confirmed=False,
                )
                updated_ids.append(ev_id)
            else:
                self.service.create_event(
                    event=new_ev,
                    actor="PLANNER",
                    is_student_confirmed=False,
                )
                created_ids.append(ev_id)

        updated_cal = self.service.store.get_or_load_calendar(student_id)
        return {
            "dry_run": False,
            "created_count": len(created_ids),
            "updated_count": len(updated_ids),
            "cancelled_count": len(cancelled_ids),
            "preserved_pinned_count": len(preserved_pinned_ids),
            "created_ids": created_ids,
            "updated_ids": updated_ids,
            "cancelled_ids": cancelled_ids,
            "preserved_pinned_ids": preserved_pinned_ids,
            "conflicts": [c.model_dump(mode="json") for c in sim_result.conflicts],
            "calendar_version": updated_cal.version,
        }

    def user_direct_edit(
        self,
        student_id: str,
        action: str,
        event_id: Optional[str] = None,
        event_data: Optional[Dict[str, Any]] = None,
        patch: Optional[Dict[str, Any]] = None,
        expected_version: Optional[int] = None,
        reason: str = "Direct edit by student",
    ) -> Dict[str, Any]:
        """
        Executes a direct edit initiated by the student/user (CREATE, UPDATE, MOVE, LOCK, DONE, CANCEL).
        When a student edits or moves a planner STUDY_BLOCK, it is automatically marked as
        created_by/source='STUDENT' (and upgraded to SOFT lock if FLEXIBLE) so the planner will not overwrite it.
        """
        act = action.strip().upper()

        if act == "CREATE":
            if not event_data:
                raise ValueError("event_data is required for USER_DIRECT_EDIT CREATE.")
            ev_type = EventType(event_data.get("type", "MISC"))
            default_lock = (
                LockLevel.HARD
                if ev_type in (EventType.MISC, EventType.COURSE, EventType.ACADEMIC)
                else LockLevel.SOFT
            )
            lock = LockLevel(event_data["lock"]) if event_data.get("lock") else default_lock
            ev = CalendarEvent(
                event_id=event_data.get("event_id") or f"evt_stu_{uuid.uuid4().hex[:8]}",
                student_id=student_id,
                type=ev_type,
                subtype=event_data.get("subtype"),
                title=event_data["title"],
                start=self._parse_dt(event_data["start"]),
                end=self._parse_dt(event_data["end"]),
                all_day=bool(event_data.get("all_day", False)),
                rrule=event_data.get("rrule"),
                busy=BusyStatus(event_data.get("busy", "BUSY")),
                lock=lock,
                links=EventLinks.model_validate(event_data.get("links", {})),
                prep=EventPrep.model_validate(event_data.get("prep", {})),
                impact=EventImpact.model_validate(event_data.get("impact", {})),
                source="STUDENT",
                created_by="STUDENT",
            )
            created = self.service.create_event(ev, actor="STUDENT", is_student_confirmed=True)
            return {
                "action": "CREATE",
                "event_id": created.event_id,
                "version": created.version,
                "pinned": self._is_pinned_study_block(created),
                "event": created.model_dump(mode="json"),
            }

        elif act in ("UPDATE", "MOVE", "LOCK", "DONE"):
            if not event_id:
                raise ValueError(f"event_id is required for USER_DIRECT_EDIT {act}.")
            active_ev = self.service.store.get_active_event(student_id, event_id)
            if not active_ev:
                raise EventNotFoundError(f"Active event '{event_id}' not found.")

            update_patch = dict(patch or {})
            if act == "MOVE" and "start" not in update_patch:
                raise ValueError("MOVE needs the new start (and end) in payload.patch, e.g. "
                                 "{\"action\": \"MOVE\", \"event_id\": ..., \"patch\": {\"start\": ..., \"end\": ...}}")
            if act == "DONE":
                update_patch["status"] = EventStatus.DONE
                hours = update_patch.pop("hours", None)  # "it took me 4 hours": replaces the block's length for the learning rate
                if hours:
                    update_patch["actual_minutes"] = round(float(hours) * 60)
            if "start" in update_patch:
                update_patch["start"] = self._parse_dt(update_patch["start"])
            if "end" in update_patch:
                update_patch["end"] = self._parse_dt(update_patch["end"])

            # Pin study blocks edited by the student so future SYNC_STUDY_PLAN runs preserve them
            if active_ev.type == EventType.STUDY_BLOCK:
                update_patch.setdefault("created_by", "STUDENT")
                if active_ev.lock == LockLevel.FLEXIBLE and "lock" not in update_patch:
                    update_patch["lock"] = LockLevel.SOFT

            ver = int(expected_version if expected_version is not None else active_ev.version)
            updated = self.service.update_event(
                student_id=student_id,
                event_id=event_id,
                patch=update_patch,
                expected_version=ver,
                actor="STUDENT",
                is_student_confirmed=True,
            )
            return {
                "action": act,
                "event_id": updated.event_id,
                "version": updated.version,
                "pinned": self._is_pinned_study_block(updated),
                "event": updated.model_dump(mode="json"),
            }

        elif act in ("CANCEL", "DELETE"):
            if not event_id:
                raise ValueError("event_id is required for USER_DIRECT_EDIT CANCEL.")
            cancelled = self.service.cancel_event(
                student_id=student_id,
                event_id=event_id,
                reason=reason,
                actor="STUDENT",
                is_student_confirmed=True,
            )
            return {
                "action": "CANCEL",
                "event_id": cancelled.event_id,
                "status": cancelled.status.value,
                "version": cancelled.version,
            }

        else:
            raise ValueError(f"Unsupported USER_DIRECT_EDIT action '{action}'.")

    def _record_audit(self, req: AgentRequest, resp: AgentResponse) -> None:
        self.audit_log.append(
            {
                "request_id": resp.request_id,
                "timestamp": resp.timestamp.isoformat(),
                "caller": req.caller,
                "resolved_policy": resp.resolved_policy,
                "student_id": req.student_id,
                "intent": resp.intent,
                "execution_mode": resp.execution_mode,
                "ok": resp.ok,
                "error": resp.error,
                "calendar_version": resp.calendar_version,
            }
        )
