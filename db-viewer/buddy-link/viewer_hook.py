"""The buddy's side of the db viewer's re-processing port, loaded by the local start script (backend/out/serve.py).

It adds POST /api/viewer/changes to the running gateway and orchestrator without changing the repository's code:

* a student change makes the planner forget its stored stages for that student, tells the chat service in its own
  terms (a ChangeEvent on its bus) and, unless the app already planned while saving, plans the student again;
* a course change reloads the course catalogue in both services, then plans the affected students.

The request and the reply are the port in ../README.md#change-protocol. The gateway also passes each change on to the
orchestrator, which only refreshes what it holds: the plan is made once, in the gateway.
"""
import json
import os
import urllib.request

SERVICES: list = []  # RecommendationService objects created in this process
CHAT: list = []      # the Orchestrator, in the orchestrator process
RANK = ["pending", "failed", "plan_rejected", "done"]
STUDENT_EVENTS = {"profile.changed", "goal.changed", "preferences.changed", "evidence.recorded"}
SESSION = "db-viewer"


def plan_problem(result: dict) -> str:
    """Why the planner kept the old plan, or "" when the new one was accepted (as the viewer's planProblem)."""
    plan = result.get("replan") or result
    if plan.get("committed") is not False:
        return ""
    problems = plan.get("validation") or []
    first = (problems[0].get("message") if problems else None) or "it did not pass the app's checks"
    return first + (f" (and {len(problems) - 1} more)" if len(problems) > 1 else "")


def _entry(student, status, detail="", version=None) -> dict:
    return {"student_id": student, "status": status, "plan_version": version, "detail": detail}


def _worst(entries: list[dict]) -> dict:
    status = next((s for s in RANK if any(e["status"] == s for e in entries)), "done")
    return {"status": status, "detail": next((e["detail"] for e in entries if e["status"] == status and e["detail"]), ""), "students": entries}


def make_event(student: str, kind: str, event_id) -> object:
    """The chat service's own ChangeEvent, as its bus expects."""
    from orchestrator.contracts.schemas import ChangeEvent
    return ChangeEvent(student_id=student, session_id=SESSION, event_type=kind, payload={"source": "db-viewer", "event_id": event_id})


def apply_change(change: dict, *, svc, rebuild, chat=None, relay=None, replan: bool = True, event=make_event) -> dict:
    """Applies one change from the viewer to this process. `rebuild(svc, chat)` reloads the catalogue."""
    payload = change.get("payload") or {}
    kind = change.get("event_type")
    students = list(payload.get("affected_students") or ([change["student_id"]] if change.get("student_id") else []))
    notes: list[str] = []
    if kind == "kb.rebuilt":
        try:
            rebuild(svc, chat)
        except Exception as error:  # noqa: BLE001  the old catalogue stays in use
            return {"status": "failed", "detail": f"The catalogue did not load, so the old one is still in use: {error}", "students": []}
        notes.append("course catalogue reloaded")
    else:
        for student in students:
            svc.orch._cache.pop(student, None)
    if chat is not None and kind in STUDENT_EVENTS:
        for student in students:
            chat.bus.publish(event(student, kind, change.get("event_id")))
        notes.append("chat service told")

    entries: list[dict] = []
    if replan:
        previous = payload.get("replanned")
        for student in students:
            if previous is not None:  # the app planned while saving: nothing to plan again
                entries.append(_entry(student, previous.get("status", "done"), previous.get("detail", ""), previous.get("plan_version")))
                continue
            try:
                result = svc.replan(student, kind if kind in {"profile.changed", "goal.changed", "preferences.changed", "evidence.recorded"} else "profile.changed")
                problem = plan_problem(result)
                entries.append(_entry(student, "plan_rejected" if problem else "done", problem, (result.get("replan") or result).get("plan_version")))
            except Exception as error:  # noqa: BLE001
                entries.append(_entry(student, "failed", str(error)))
    reply = _worst(entries)
    if relay is not None:
        try:
            other = relay(change)
            notes.append(other.get("detail") or "chat service refreshed")
        except Exception as error:  # noqa: BLE001
            notes.append(f"the chat service did not answer ({error}); send again once it is running")
            if reply["status"] == "done":
                reply["status"] = "pending"
    reply["detail"] = "; ".join(x for x in [reply["detail"], *notes] if x)
    return reply


# ---------------------------------------------------------------------------------------------- live services
def rebuild(svc, chat) -> None:
    """A new planner engine on the current catalogue; the old one stays if the new one cannot be built."""
    from recommendation_system.src.pipeline import RecommendationEngine
    engine = RecommendationEngine(svc.store)
    svc.orch.engine = engine
    svc.orch._cache.clear()
    if chat is not None:
        from orchestrator.engines.adapters import KB
        chat.engines.kb = KB(svc.store.load_kb())
        if getattr(chat, "retrieval", None) is not None:
            chat.retrieval.kb = chat.engines.kb


def _relay_to_chat(change: dict) -> dict:
    key = os.getenv("ORCH_API_KEY", "")
    request = urllib.request.Request(os.getenv("ORCH_URL", "http://127.0.0.1:8200") + "/api/viewer/changes?refresh_only=1",
                                     data=json.dumps(change).encode(), method="POST",
                                     headers={"content-type": "application/json", "x-api-key": key})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def _add_route(app, role: str) -> None:
    from fastapi import HTTPException, Request
    from starlette.concurrency import run_in_threadpool

    def work(change: dict, refresh_only: bool) -> dict:
        chat = CHAT[0] if CHAT else None
        svc = chat.engines.rec if chat is not None else SERVICES[0]
        return apply_change(change, svc=svc, rebuild=rebuild, chat=chat,
                            relay=None if (role == "orchestrator" or refresh_only) else _relay_to_chat, replan=not refresh_only)

    async def endpoint(request: Request, refresh_only: int = 0):
        if getattr(request.state, "principal", "*") != "*":
            raise HTTPException(403, "service key required")
        return await run_in_threadpool(work, await request.json(), bool(refresh_only) or role == "orchestrator")

    app.add_api_route("/api/viewer/changes", endpoint, methods=["POST"], include_in_schema=False)


def install(module: str) -> None:
    """Call before the service module starts: records its planner objects and adds the route."""
    import recommendation_system.src.service as service
    original = service.RecommendationService.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        SERVICES.append(self)

    service.RecommendationService.__init__ = init
    if module == "agent_gateway":
        import agent_gateway.app as gateway
        make = gateway.create_app
        gateway.create_app = lambda *a, **k: (lambda app: (_add_route(app, "gateway"), app)[1])(make(*a, **k))
    elif module == "orchestrator":
        import orchestrator.api.app as chat
        build, make = chat.build_orchestrator, chat.create_app
        chat.build_orchestrator = lambda *a, **k: (lambda orc: (CHAT.append(orc), orc)[1])(build(*a, **k))
        chat.create_app = lambda *a, **k: (lambda app: (_add_route(app, "orchestrator"), app)[1])(make(*a, **k))
