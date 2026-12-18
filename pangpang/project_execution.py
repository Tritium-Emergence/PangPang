"""Project execution choices on the existing Work/Task/Dependency machinery.

Preferences select a role's executor; they never weaken RootRequest authority.
Templates describe collaboration, not a second scheduler or business validator.
"""
import copy
import time

from .store import Fault
from . import dreaming, usage


TEMPLATES = {
    "T1": {"name": "Solo", "zh": "单负责人", "instruction":
        "One responsible Bot integrates the result. Delegate only when the goal calls for it."},
    "T2": {"name": "Owner + Review", "zh": "负责人＋独立审核", "instruction":
        "The owner prepares a candidate, requests independent review of that candidate, then resolves findings and integrates. Use distinct tasks and artifact references. Review is not a new approval authority; no fixed model family or reviewer count is required."},
    "T3": {"name": "Adaptive Team", "zh": "团队协作", "instruction":
        "The owner may use the configured collaborators through existing delegate/submit_task tools. Parallelize independent scopes; await real dependencies and integrate. Isolate conflicting writes. A stated delegation is not an actual task."},
    "T4": {"name": "Multi-Route Research", "zh": "多路探索", "instruction":
        "Explore a small bounded set of independent routes only when useful, compare their actual evidence and converge under one owner. Stop expanding at the budget/deadline. Do not silently repeat failed side effects."},
    "T5": {"name": "Deep Verification", "zh": "专项核查", "instruction":
        "Freeze the candidate via artifact references/digests. Investigate concrete defects and evidence; keep the candidate unchanged, write the review as a separate artifact. Do not redo the whole task or mandate multiple reviewers. Read-only intent is not OS isolation."},
}
ROLES = {"owner", "review", "expert", "research", "verify", "integrate"}


def default():
    return {"template_id": "T1", "template_version": 1,
            "owner_installation_id": None, "collaborators": [],
            "knowledge_connection_ids": [], "lean_enabled": False,
            "budget": {"time_limit_s": None, "token_limit": None,
                       "max_parallel_tasks": None, "max_branches": None}}


def normalize(service, value, owner, members):
    if not isinstance(value, dict):
        raise Fault("invalid_project_execution", 400)
    allowed = set(default()) - {"template_version"}
    if set(value) - allowed:
        raise Fault("invalid_project_execution", 400)
    result = default()
    result.update(copy.deepcopy(value))
    if (not isinstance(result["template_id"], str) or result["template_id"] not in TEMPLATES
            or type(result["lean_enabled"]) is not bool):
        raise Fault("invalid_project_execution", 400)
    def installation(key, bot_id):
        if key is None:
            return
        if not isinstance(key, str) or key not in service.execution.installations:
            raise Fault("unknown_installation", 400)
        row = service.execution.installations[key]
        bots = row.get("allowed_bots")
        if bots and bot_id not in bots:
            raise Fault("executor_bot_forbidden", 403)
    installation(result["owner_installation_id"], owner)
    collaborators = result["collaborators"]
    if not isinstance(collaborators, list) or len(collaborators) > 16:
        raise Fault("invalid_project_collaborators", 400)
    for item in collaborators:
        if not isinstance(item, dict) or set(item) - {"role", "bot_id", "installation_id"}:
            raise Fault("invalid_project_collaborators", 400)
        if (not isinstance(item.get("role"), str)
                or item.get("role") not in ROLES - {"owner", "integrate"}
                or not isinstance(item.get("bot_id"), str) or item["bot_id"] not in members):
            raise Fault("invalid_project_collaborators", 400)
        installation(item.get("installation_id"), item["bot_id"])
    connections = result["knowledge_connection_ids"]
    if (not isinstance(connections, list) or len(connections) > 16
            or any(not isinstance(key, str) or not key for key in connections)
            or len(set(connections)) != len(connections)):
        raise Fault("invalid_knowledge_connections", 400)
    for key in connections:
        service.store.get("knowledge_connection", key)
    budget = result["budget"]
    bounds = {"time_limit_s": (1, 31 * 86400), "token_limit": (1, 10**12),
              "max_parallel_tasks": (1, 32), "max_branches": (1, 32)}
    if not isinstance(budget, dict) or set(budget) - set(bounds):
        raise Fault("invalid_project_budget", 400)
    for key, (low, high) in bounds.items():
        val = budget.get(key)
        if val is not None and (type(val) is not int or not low <= val <= high):
            raise Fault("invalid_project_budget", 400)
    result["budget"] = {key: budget.get(key) for key in bounds}
    return result


def policy(service, work, root_id=None, *, freeze=False):
    """Freeze per user request, not per lifetime of a reusable project room."""
    with service.store.atomic():
        root = service.store.get("root_request", root_id) if root_id else None
        if root and "execution_policy" in root:
            return copy.deepcopy(root["execution_policy"])
        project_id = work.get("project_id")
        # Unattached memory uses a directory key, not a persisted project.
        # All other project references must still resolve before admission.
        if work.get("kind") == "dreaming" and project_id == dreaming.UNCATEGORIZED_ID:
            project_id = None
        result = default()
        if project_id:
            project = service.store.get("project", project_id)
            result.update(copy.deepcopy(project.get("execution") or {}))
            result.update(project_id=project_id, project_revision=project.get("revision"),
                          owner_bot_id=project["owner_bot_id"])
            # A project clock starts on its first admitted request. Subsequent
            # messages/roots/children do not buy another full time allowance.
            if freeze and root and not project.get("execution_started_at"):
                project["execution_started_at"] = time.time()
                service.store.put("project", project)
            started = project.get("execution_started_at")
        else:
            result["owner_bot_id"] = work["owner_bot_id"]
            started = root.get("created") if root else None
        limit = result["budget"].get("time_limit_s")
        result["deadline_at"] = started + limit if started and limit else None
        result["budget_scope"] = "project:" + project_id if project_id else "root:" + (root_id or work["id"])
        result["knowledge_bindings"] = [{"id": key, "revision": service.store.get("knowledge_connection", key)["revision"]}
                                        for key in result["knowledge_connection_ids"]]
        if freeze and root:
            root["execution_policy"] = result
            service.store.put("root_request", root)
        return result


def task_body(service, bot_id, work, body, root_id=None, *, settings=None):
    settings = settings or policy(service, dict(work, owner_bot_id=work.get("owner_bot_id") or bot_id),
                                  root_id, freeze=bool(root_id))
    result = dict(body)
    role = result.get("execution_role", "owner" if bot_id == settings["owner_bot_id"] else "expert")
    if not isinstance(role, str) or role not in ROLES:
        raise Fault("invalid_execution_role", 400)
    result["execution_role"] = role
    preferred = settings["owner_installation_id"] if role in {"owner", "integrate"} else None
    if bot_id != settings["owner_bot_id"]:
        preferred = None
    for collaborator in settings["collaborators"]:
        if collaborator["role"] == role and collaborator["bot_id"] == bot_id:
            preferred = collaborator.get("installation_id")
            break
    if preferred and not result.get("installation_id"):
        result["installation_id"] = preferred
    return result, settings


def brief(settings):
    return {"template": dict(id=settings["template_id"], **TEMPLATES[settings["template_id"]]),
            "owner_bot_id": settings["owner_bot_id"],
            "owner_installation_preference": settings.get("owner_installation_id"),
            "collaborators": settings["collaborators"],
            "knowledge_connection_ids": settings["knowledge_connection_ids"],
            "lean_enabled": settings["lean_enabled"],
            "budget": settings["budget"], "deadline_at": settings.get("deadline_at"),
            "budget_mode": "soft: reported usage stops new calls; native in-flight work may exceed the limit",
            "continuity": "Existing Work/checkpoint/artifacts; a new Task is a fresh native session unless an explicit capability says otherwise."}


def denied(service, settings, *, now=None):
    now = time.time() if now is None else now
    deadline = settings.get("deadline_at")
    if deadline is not None and now >= deadline:
        return "project_deadline_exceeded"
    limit = settings.get("budget", {}).get("token_limit")
    if limit and usage.totals(service, settings["budget_scope"])["known_tokens"] >= limit:
        return "project_token_budget"
    return None


def require_budget(service, settings):
    code = denied(service, settings)
    if code:
        raise Fault(code, 409, retryable_in_same_turn=False,
                    advice="Preserve results and report the limit. Do not create another branch or retry to reset it.")


def turn_budget(service, turn):
    work = service.store.get("work", turn["work_id"])
    root_id = turn.get("accounted_root_request_id") or turn.get("trigger_root_request_id")
    settings = policy(service, work, root_id, freeze=True)
    require_budget(service, settings)
    return settings


def capacity(service, task, active):
    settings = task.get("execution_policy") or {}
    cap = settings.get("budget", {}).get("max_parallel_tasks")
    if not cap:
        return True
    scope = settings.get("budget_scope")
    return sum(1 for t in active if (t.get("execution_policy") or {}).get("budget_scope") == scope) < cap


def charge_branch(service, root_id, settings):
    """Count admitted expansion across the budget scope, without refunds."""
    kind = "project" if settings.get("project_id") else "root_request"
    key = settings.get("project_id") or root_id
    with service.store.atomic():
        scope = service.store.get(kind, key)
        cap = settings["budget"].get("max_branches")
        if cap and scope.get("execution_branch_count", 0) >= cap:
            raise Fault("project_branch_limit", 409, retryable_in_same_turn=False)
        scope["execution_branch_count"] = scope.get("execution_branch_count", 0) + 1
        service.store.put(kind, scope)


def pending_deadlines(service):
    """Only live work can schedule a deadline wake; old roots cannot spin it."""
    for kind, field in (("turn", "accounted_root_request_id"), ("task", "root_request_id")):
        for status in ("queued", "awaiting_approval", "starting", "running", "cancel_requested", "unknown"):
            for row in service._all(kind, status=status):
                root_id = row.get(field) or row.get("trigger_root_request_id")
                root = usage._optional(service.store, "root_request", root_id) if root_id else None
                deadline = ((root or {}).get("execution_policy") or {}).get("deadline_at")
                if deadline:
                    yield row["work_id"], deadline


def next_deadline(service, now):
    return min((deadline for _, deadline in pending_deadlines(service) if deadline > now), default=None)


def expire(service, now=None):
    """Use the existing cancellation chain; unknown attempts keep quarantine."""
    now = time.time() if now is None else now
    work_ids = {key for key, deadline in pending_deadlines(service) if now >= deadline}
    changed = False
    for work_id in work_ids:
        work = service.store.get("work", work_id)
        if not work.get("execution_limit_stop"):
            # Cancellation is idempotent. Mark completion afterwards: a crash or
            # exception before cancellation must never suppress the next retry.
            service.cancel_work(work_id)
            work = service.store.get("work", work_id)
            work["execution_limit_stop"] = "project_deadline_exceeded"
            service.store.put("work", work)
            changed = True
    return changed


def room_delegation(service, work, bot_id, root_id=None):
    if not work or work.get("owner_bot_id") != bot_id:
        return False
    settings = policy(service, work, root_id)
    return settings["template_id"] in {"T2", "T3", "T4", "T5"} and bool(settings["collaborators"])


def view(service, kind, key, *, offset=0):
    is_project = kind == "projects"
    entity = service.store.get("project" if is_project else "work", key)
    field = "project_id" if is_project else "work_id"
    scope = ("project:" if is_project else "work:") + key
    events = service._all("usage_event", **{field: key})
    from . import experience
    summaries = experience.list_scope(service, field, key)
    summaries.sort(key=lambda row: (row.get("created", 0), row["id"]), reverse=True)
    offset = max(0, int(offset))
    rows = summaries[offset:offset + 20]
    settings = entity.get("execution") or default() if is_project else policy(service, entity)
    by_source = {}
    for event in events:
        source = event.get("purpose") if event.get("purpose") == "compaction" else event.get("source", "unknown")
        counts = by_source.setdefault(source, {"known_tokens": 0, "unknown_events": 0, "events": 0})
        values = usage._contribution(event)
        for name in counts:
            counts[name] += values[name]
    tasks = service._all("task", **{field: key})
    now = time.time()
    by_task = {event.get("task_id"): event for event in events if event.get("task_id")}
    measurements = []
    for task in sorted(tasks, key=lambda t: t.get("created", 0), reverse=True)[:20]:
        event = by_task.get(task["id"], {})
        measurements.append({"task_id": task["id"], "installation_id": task.get("installation_id"),
            "role": task.get("execution_role", "owner"), "status": task.get("status"),
            "measured": event.get("measured"), "timing": usage.task_timing(task, now),
            "native_duration_seconds": event.get("duration_s")})
    capabilities = [{"task_id": task["id"], "installation_id": task.get("installation_id"),
                     "lean": (task.get("receipt") or {}).get("lean"),
                     "knowledge": (task.get("receipt") or {}).get("knowledge")}
                    for task in tasks if task.get("lean_enabled") or task.get("knowledge_connections")]
    return {"scope": scope, "as_of": now, "configuration": settings,
            "usage": usage.totals(service, scope), "usage_sources": by_source,
            "unattributed_routing_usage": usage.totals(service, "service:routing"),
            "usage_breakdown": usage.breakdown(events), "task_measurements": measurements, "task_count": len(tasks),
            "summaries": rows, "summary_count": len(summaries),
            "next_offset": offset + len(rows) if offset + len(rows) < len(summaries) else None,
            "capabilities": capabilities, "knowledge_isolation": "external service authorization; not an OS sandbox"}
