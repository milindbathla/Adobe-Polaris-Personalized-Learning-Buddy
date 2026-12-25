"""The only way the chat agent reaches the engines: the Agent Gateway's tool registry (component_io.md section 0).

Every call returns the gateway's envelope unchanged: {"ok": true, "tool", "result"} or {"ok": false, "tool",
"error", "message"}. Arguments the model must never choose (student id, time, caller role, "the student asked")
are overwritten here, on every call (chat_agent_plan.md section 3).
"""
from __future__ import annotations

import threading
from typing import Any, Optional, Protocol

import httpx

# argument names the server always sets itself
STUDENT_ID_ARGS = ("student_id", "assessment_student_id", "recommendation_student_id", "calendar_student_id")
# turn_text: knowledge.answer's conversation inputs, filled by the chat agent from its own log (D134)
INJECTED_ARGS = frozenset(STUDENT_ID_ARGS + ("now", "caller", "student_requested", "turn_text"))
CALLER_ROLE = "CONVERSATION_AGENT"


class Gateway(Protocol):
    def execute(self, tool: str, args: dict[str, Any]) -> dict[str, Any]: ...

    def tool_specs(self) -> dict[str, dict[str, Any]]: ...


class HttpGateway:
    """POST /api/agent/execute on a running gateway, with the service key, as the website and DB viewer call it."""

    def __init__(self, url: str, key: str = "", timeout_s: float = 300.0):
        self.url = url.rstrip("/")
        self.headers = {"x-agent-name": "chat_agent", **({"x-api-key": key} if key else {})}
        self.client = httpx.Client(timeout=timeout_s)
        self._specs: Optional[dict[str, dict[str, Any]]] = None
        self._lock = threading.Lock()

    def execute(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            r = self.client.post(f"{self.url}/api/agent/execute", headers=self.headers,
                                 json={"tool": tool, "arguments": args})
            body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            return {"ok": False, "tool": tool, "error": "GATEWAY_UNREACHABLE", "message": f"{type(e).__name__}: {e}"}
        if not isinstance(body, dict) or "ok" not in body:
            return {"ok": False, "tool": tool, "error": "GATEWAY_BAD_RESPONSE", "message": str(body)[:300]}
        return body

    def tool_specs(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            if self._specs is None:
                r = self.client.get(f"{self.url}/api/agent/tools", headers=self.headers)
                r.raise_for_status()
                d = r.json()
                rows = d.get("tools", d) if isinstance(d, dict) else d
                self._specs = {t["name"]: t for t in rows}
            return self._specs


class RegistryGateway:
    """The same interface over an in-process ``agent_gateway.registry.ToolRegistry`` (tests, one-process runs)."""

    def __init__(self, registry: Any):
        self.reg = registry

    def execute(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        return self.reg.execute(tool, args, caller="chat_agent")

    def tool_specs(self) -> dict[str, dict[str, Any]]:
        return {t["name"]: t for t in self.reg.schemas()}


def inject(spec: dict[str, Any], args: dict[str, Any], student_id: str, now_iso: str,
           student_requested: bool = False) -> dict[str, Any]:
    """Overwrite the server-owned arguments the tool accepts; drop them where it does not (the gateway refuses
    unknown keys)."""
    props = (spec.get("parameters") or {}).get("properties") or {}
    out = {k: v for k, v in (args or {}).items() if k not in INJECTED_ARGS}
    for k in STUDENT_ID_ARGS:
        if k in props:
            out[k] = student_id
    if "now" in props:
        out["now"] = now_iso
    if "caller" in props:
        out["caller"] = CALLER_ROLE
    if "student_requested" in props:
        out["student_requested"] = bool(student_requested)
    return out


def model_schema(spec: dict[str, Any]) -> dict[str, Any]:
    """The tool's JSON schema as the model sees it: without the server-owned arguments."""
    params = dict(spec.get("parameters") or {"type": "object", "properties": {}})
    props = {k: v for k, v in (params.get("properties") or {}).items() if k not in INJECTED_ARGS}
    req = [k for k in params.get("required") or [] if k not in INJECTED_ARGS]
    return {**params, "properties": props, "required": req}
