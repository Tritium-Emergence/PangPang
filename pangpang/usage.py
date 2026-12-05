"""Usage facts, independent of delivery and authorization.

One record describes one provider call or one inclusive executor receipt. Native
subcalls already included by a harness are not charged again. Missing usage is
explicitly unknown; known subtotals must never be presented as complete totals.
The existing Store transaction owns deduplication and materialized aggregates.
"""
import math
import time

from .store import Fault, digest, uid


def _count(value):
    return value if type(value) is int and 0 <= value <= 10**15 else None


def bounded(raw):
    # Usage is numeric evidence, not a second place to persist arbitrary text,
    # credentials, deeply nested provider data or unbounded payloads.
    if not isinstance(raw, dict):
        return None
    keys = {"input", "output", "input_tokens", "output_tokens", "inputTokens", "outputTokens",
            "prompt_tokens", "completion_tokens", "cacheRead", "cacheWrite",
            "cache_read_input_tokens", "cachedInputTokens", "cache_creation_input_tokens",
            "reasoning", "reasoning_tokens", "reasoningOutputTokens", "totalTokens", "total_tokens"}
    return {key: value for key, value in raw.items() if key in keys and _count(value) is not None}


def normalize(raw, dialect="pi"):
    raw = raw if isinstance(raw, dict) else {}
    dialect = dialect if isinstance(dialect, str) else "unknown"
    def first(*keys):
        return next((v for k in keys if (v := _count(raw.get(k))) is not None), None)
    inputs = first("input", "input_tokens", "inputTokens", "prompt_tokens")
    outputs = first("output", "output_tokens", "outputTokens", "completion_tokens")
    cached = first("cacheRead", "cache_read_input_tokens", "cachedInputTokens")
    cache_write = first("cacheWrite", "cache_creation_input_tokens")
    reasoning = first("reasoning", "reasoning_tokens", "reasoningOutputTokens")
    total = first("totalTokens", "total_tokens")
    if total is None and inputs is not None and outputs is not None:
        total = inputs + outputs
        # Pi and Anthropic distinguish cache input from uncached input. OpenAI /
        # Codex cached input and reasoning are subsets, not additional tokens.
        if dialect in {"pi", "anthropic", "claude"}:
            total += (cached or 0) + (cache_write or 0)
    return {"input_tokens": inputs, "output_tokens": outputs,
            "cache_read_tokens": cached, "cache_write_tokens": cache_write,
            "reasoning_tokens": reasoning, "total_tokens": total,
            "coverage": "reported" if total is not None else "unknown"}


def _optional(store, kind, key):
    try:
        return store.get(kind, key)
    except Fault as error:
        if error.code != "not_found":
            raise
        return None


def scopes(work, root_id):
    return [value for value in ("work:" + work["id"],
            "project:" + work["project_id"] if work.get("project_id") else None,
            "root:" + root_id if root_id else None) if value]


def _bound_work(service, work, root_id, task=None):
    if task is not None and "project_id" in task:
        return dict(work, project_id=task["project_id"])
    root = _optional(service.store, "root_request", root_id) if root_id else None
    settings = (root or {}).get("execution_policy")
    return dict(work, project_id=settings.get("project_id")) if settings else work


def _contribution(row):
    measured = row.get("measured") or {}
    return {"events": 1, "known_tokens": measured.get("total_tokens") or 0,
            "unknown_events": int(measured.get("coverage") != "reported"),
            "active_seconds": row.get("duration_s") or 0,
            "in_flight": int(row.get("status") == "pending")}


def save(service, row):
    """Upsert a stable measurement identity; aggregate only its actual delta."""
    with service.store.atomic():
        old = _optional(service.store, "usage_event", row["id"])
        if old and old.get("fingerprint") == row.get("fingerprint"):
            return old
        if old and old.get("scopes") != row.get("scopes"):
            raise Fault("usage_scope_conflict", 409)
        before = _contribution(old) if old else {}
        after = _contribution(row)
        for scope in row["scopes"]:
            total = _optional(service.store, "usage_total", scope) or {"id": scope}
            for key, value in after.items():
                total[key] = total.get(key, 0) + value - before.get(key, 0)
            total["updated"] = time.time()
            service.store.put("usage_total", total)
        return service.store.put("usage_event", row)


def begin_call(service, turn, profile, *, purpose="solve"):
    work = service.store.get("work", turn["work_id"])
    root_id = turn.get("accounted_root_request_id") or turn.get("trigger_root_request_id")
    work = _bound_work(service, work, root_id)
    row = {"id": uid("usage"), "work_id": work["id"],
           "project_id": work.get("project_id"), "owner_bot_id": turn.get("bot_id"),
           "root_request_id": root_id, "turn_id": turn["id"],
           "boot_id": service.boot_id,
           "source": "planner", "purpose": purpose, "status": "pending",
           "requested_model": profile.get("model"), "profile_id": profile.get("id"),
           "created": time.time(), "scopes": scopes(work, root_id),
           "measured": normalize(None), "raw_usage": None, "inclusive": True}
    row["fingerprint"] = digest([row["id"], "pending"])
    return save(service, row)["id"]


def begin_routing(service, profile):
    # A continuation decision has no known Work yet. Keep its actual cost in a
    # separate service scope rather than guessing or charging several projects.
    row = {"id": uid("usage"), "boot_id": service.boot_id,
           "source": "planner", "purpose": "routing", "status": "pending",
           "requested_model": profile.get("model"), "profile_id": profile.get("id"),
           "created": time.time(), "scopes": ["service:routing"],
           "measured": normalize(None), "raw_usage": None, "inclusive": True}
    row["fingerprint"] = digest([row["id"], "pending"])
    return save(service, row)["id"]


def finish_call(service, event_id, raw=None, *, dialect="pi", error=None):
    with service.store.atomic():
        row = service.store.get("usage_event", event_id)
        if row["status"] != "pending":
            return row
        row.update(status="failed" if error else "completed", ended=time.time(),
                   raw_usage=bounded(raw),
                   measured=normalize(raw, dialect), error=error)
        row["duration_s"] = max(0, row["ended"] - row["created"])
        row["fingerprint"] = digest([row["status"], row["raw_usage"], error])
        return save(service, row)


def receipt(service, task, receipt):
    """An inclusive execution measurement; never infer a model from adapter name."""
    work = _optional(service.store, "work", task["work_id"]) or {
        "id": task["work_id"], "owner_bot_id": task.get("owner_bot_id"), "project_id": task.get("project_id")}
    work = _bound_work(service, work, task.get("root_request_id"), task)
    raw = receipt.get("usage")
    measured = normalize(raw, receipt.get("usage_dialect", "unknown"))
    if receipt.get("usage_coverage") != "complete":
        measured["coverage"] = "partial" if measured["total_tokens"] is not None else "unknown"
    if isinstance(receipt.get("not_launched"), str) and receipt["not_launched"] in {"runner_prelaunch", "queued_cancel", "coordinator_prelaunch"}:
        measured = normalize({"total_tokens": 0})
    row = {"id": "usage-exec-" + task["execution_id"], "work_id": work["id"],
           "project_id": work.get("project_id"), "owner_bot_id": task["owner_bot_id"],
           "root_request_id": task.get("root_request_id"), "task_id": task["id"],
           "execution_id": task["execution_id"], "host_id": task["host_id"],
           "installation_id": task["installation_id"], "source": "executor",
           "purpose": task.get("execution_role", "owner"), "status": receipt.get("status"),
           "model": receipt.get("usage_model")[:200] if isinstance(receipt.get("usage_model"), str) else None,
           "reported_models": [model[:200] for model in receipt.get("usage_models", [])[:16]
                               if isinstance(model, str)] if isinstance(receipt.get("usage_models"), list) else [],
           "created": task.get("created"),
           "started": receipt.get("started"), "ended": receipt.get("ended"),
           "raw_usage": bounded(raw), "measured": measured, "inclusive": True,
           "semantics": receipt.get("usage_semantics") if receipt.get("usage_semantics") in {
               "inclusive_snapshot", "deduplicated_step_deltas"} else "unspecified",
           "scopes": scopes(work, task.get("root_request_id"))}
    start, end = receipt.get("started"), receipt.get("ended")
    if (type(start) in (int, float) and type(end) in (int, float)
            and math.isfinite(start) and math.isfinite(end) and end >= start):
        row["duration_s"] = end - start
    row["fingerprint"] = digest(row)
    return save(service, row)


def begin_execution(service, task):
    existing = _optional(service.store, "usage_event", "usage-exec-" + task["execution_id"])
    if existing:
        return existing
    return receipt(service, task, {"status": "pending"})


def recover(service):
    """A dead coordinator cannot still own a model-call measurement.

    Keep its usage unknown. Do not turn offline time into measured call time, or
    touch native executor attempts which may still be running on another device.
    """
    for row in service._all("usage_event", status="pending"):
        if row.get("source") == "planner" and row.get("boot_id") != service.boot_id:
            row.update(status="unconfirmed", error="coordinator_restarted", duration_s=None,
                       measurement_closed_at=time.time())
            row["fingerprint"] = digest([row["id"], "coordinator_restarted"])
            save(service, row)


def totals(service, scope):
    total = _optional(service.store, "usage_total", scope) or {
        "id": scope, "events": 0, "known_tokens": 0, "unknown_events": 0,
        "active_seconds": 0, "in_flight": 0}
    return dict(total, coverage="partial" if total.get("unknown_events") else
                "reported" if total.get("events") else "unmeasured",
                budget_mode="soft", currency_cost=None)


def breakdown(events):
    groups = {}
    for event in events:
        identity = (event.get("source"), event.get("installation_id"), event.get("purpose"),
                    event.get("requested_model"), tuple(event.get("reported_models") or []))
        group = groups.setdefault(identity, {"source": identity[0], "installation_id": identity[1],
            "purpose": identity[2], "requested_model": identity[3], "reported_models": list(identity[4]),
            "events": 0, "known_tokens": 0, "unknown_events": 0, "active_seconds": 0, "in_flight": 0})
        for key, value in _contribution(event).items():
            group[key] += value
    return list(groups.values())


def task_timing(task, now):
    """Coordinator elapsed/queue clocks stay separate from native run duration."""
    created, admitted, approved = task.get("created"), task.get("started"), task.get("approved_at")
    terminal = task.get("status") in {"succeeded", "failed", "cancelled"}
    end = task.get("ended") if terminal else now
    def interval(start, finish):
        return max(0, finish - start) if type(start) in (int, float) and type(finish) in (int, float) else None
    wait = interval(created, approved or end) if task.get("approval_required") else None
    queue_start = approved if task.get("approval_required") else created
    return {"wall_seconds": interval(created, end), "approval_wait_seconds": wait,
            "queue_seconds": interval(queue_start, admitted or end),
            "coordinator_active_seconds": interval(admitted, end), "open": not terminal}
