"""Tool registry: one declarative definition per tool, served as REST, as function-calling schemas
(OpenAI / Anthropic / MCP-style), and through a single execute endpoint.

Canonical names are dotted like the calendar's tools (``assessment.start_session``). Function-calling
APIs only accept ``^[a-zA-Z0-9_-]+$``, so exported schemas use ``assessment__start_session``; execute()
accepts either form.

Every call returns one envelope:
    {"ok": true,  "tool": name, "result": {...}}
    {"ok": false, "tool": name, "error": CODE, "message": "..."}
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

# error code -> HTTP status (REST layer)
HTTP_STATUS = {"INVALID_REQUEST": 400, "INVALID_ARGUMENTS": 400, "UNKNOWN_ID": 400, "UNKNOWN_TOOL": 404,
               "NOT_FOUND": 404, "ALREADY_EXISTS": 409, "NOT_SERVED": 409, "SESSION_CLOSED": 409,
               "ITEM_NOT_SERVABLE": 409, "GOAL_SWITCH_REJECTED": 422, "GRADING_ERROR": 422,
               "LLM_NOT_CONFIGURED": 503, "UNAUTHORIZED": 401, "INTERNAL_ERROR": 500,
               # calendar object
               "LOCK_VIOLATION": 403, "POLICY_FORBIDDEN": 403, "VERSION_MISMATCH": 409, "OVERLAP": 409,
               "CALENDAR_AGENT_ERROR": 400,
               # workbook
               "CONFLICT": 409, "UPSTREAM": 502, "OCR_NOT_CONFIGURED": 503}

_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]
    mutates: bool = False
    slow: bool = False          # needs an LLM / runs a background job
    tags: list[str] = field(default_factory=list)

    @property
    def fn_name(self) -> str:
        return self.name.replace(".", "__")


def obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


def check_args(schema: dict[str, Any], args: dict[str, Any]) -> None:
    """Small JSON-schema subset check: required keys, no unknown keys, top-level types and enums."""
    if not isinstance(args, dict):
        raise ToolError("INVALID_ARGUMENTS", "arguments must be a JSON object")
    props = schema.get("properties", {})
    missing = [k for k in schema.get("required", []) if k not in args or args[k] is None]
    if missing:
        raise ToolError("INVALID_ARGUMENTS", f"missing required arguments: {missing}")
    if schema.get("additionalProperties") is False:
        extra = sorted(set(args) - set(props))
        if extra:
            raise ToolError("INVALID_ARGUMENTS", f"unknown arguments {extra}; expected {sorted(props)}")
    for k, v in args.items():
        spec = props.get(k) or {}
        if v is None:
            continue
        t = spec.get("type")
        py = _TYPES.get(t) if isinstance(t, str) else None
        if py and (not isinstance(v, py) or (t in ("integer", "number") and isinstance(v, bool))):
            raise ToolError("INVALID_ARGUMENTS", f"argument {k!r} must be {t}")
        if "enum" in spec and v not in spec["enum"]:
            raise ToolError("INVALID_ARGUMENTS", f"argument {k!r} must be one of {spec['enum']}")


class AuditLog:
    """Append-only JSONL of tool calls: caller, tool, argument keys (not values), outcome, latency."""

    def __init__(self, path: str | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()

    def write(self, row: dict[str, Any]) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")


class ToolRegistry:
    def __init__(self, audit_path: str | None = None):
        self.tools: dict[str, Tool] = {}
        self.audit = AuditLog(audit_path if audit_path is not None else os.getenv("AGENT_AUDIT_LOG"))

    def add(self, tool: Tool) -> Tool:
        if tool.name in self.tools:
            raise ValueError(f"duplicate tool {tool.name}")
        self.tools[tool.name] = tool
        return tool

    def resolve(self, name: str) -> Tool:
        t = self.tools.get(name) or self.tools.get(name.replace("__", "."))
        if t is None:
            raise ToolError("UNKNOWN_TOOL", f"unknown tool {name!r}; GET /api/agent/tools lists them")
        return t

    def schemas(self, fmt: str = "generic", prefix: str | None = None) -> list[dict[str, Any]]:
        out = []
        for t in self.tools.values():
            if prefix and not t.name.startswith(prefix):
                continue
            if fmt == "openai":
                out.append({"type": "function", "function": {"name": t.fn_name, "description": t.description,
                                                              "parameters": t.parameters}})
            elif fmt in ("anthropic", "mcp"):
                key = "input_schema" if fmt == "anthropic" else "inputSchema"
                out.append({"name": t.fn_name, "description": t.description, key: t.parameters})
            else:
                out.append({"name": t.name, "function_name": t.fn_name, "description": t.description,
                            "parameters": t.parameters, "mutates": t.mutates, "slow": t.slow, "tags": t.tags})
        return out

    def execute(self, name: str, args: dict[str, Any] | None, caller: str = "anonymous") -> dict[str, Any]:
        started = time.perf_counter()
        args = args or {}
        tool_name = name
        try:
            tool = self.resolve(name)
            tool_name = tool.name
            check_args(tool.parameters, args)
            result = tool.handler(args)
            env = {"ok": True, "tool": tool_name, "result": result}
        except ToolError as e:
            env = {"ok": False, "tool": tool_name, "error": e.code, "message": str(e)}
        except FileNotFoundError as e:
            env = {"ok": False, "tool": tool_name, "error": "NOT_FOUND", "message": str(e)}
        except Exception as e:  # service errors carry .code; anything else is a bug
            code = getattr(e, "code", None)
            if code:
                env = {"ok": False, "tool": tool_name, "error": code, "message": str(e)}
            elif isinstance(e, (ValueError, KeyError, TypeError)):
                env = {"ok": False, "tool": tool_name, "error": "INVALID_REQUEST", "message": str(e)}
            else:
                log.exception("tool %s crashed", tool_name)
                env = {"ok": False, "tool": tool_name, "error": "INTERNAL_ERROR", "message": f"{type(e).__name__}: {e}"}
        self.audit.write({"at": datetime.now().astimezone().isoformat(timespec="seconds"), "caller": caller,
                          "tool": tool_name, "arg_keys": sorted(args) if isinstance(args, dict) else [],
                          "ok": env["ok"], "error": env.get("error"),
                          "ms": round((time.perf_counter() - started) * 1000, 1)})
        return env
