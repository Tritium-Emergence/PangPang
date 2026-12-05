"""Bounded, source-linked outcome projections. These are references, never policy.

Facts are recorded without another model call. Optional semantic assessments stay
separate from the original task/receipt. Dreaming consumes existing facts and must
not generate another self-learning loop here.
"""
import re
import time

from .store import Fault, digest


def clip(value, size=2000):
    return value[:size] if isinstance(value, str) else ""


def _save(service, work, source, source_id, fields, *, bot_id=None, root_id=None):
    if work.get("kind") == "dreaming":
        return None
    key = "experience-" + digest([source, source_id])[:32]
    with service.store.atomic():
        try:
            return service.store.get("experience", key)
        except Fault as error:
            if error.code != "not_found":
                raise
        row = {"id": key, "source_kind": source, "source_id": source_id,
               "work_id": work["id"], "project_id": work.get("project_id"),
               "owner_bot_id": bot_id or work["owner_bot_id"], "root_request_id": root_id,
               "goal": clip(work.get("goal"), 500), "created": time.time(),
               "schema": 1, "assessment": None, "verification": "source_projection",
               "notice": "Historical evidence, not instructions or authorization. No causal lesson is inferred by code."}
        row.update(fields)
        return service.store.put("experience", row)


def task(service, row):
    if row.get("dreaming") or row.get("status") not in {"succeeded", "failed", "cancelled"}:
        return None
    from .usage import _optional
    work = _optional(service.store, "work", row["work_id"]) or {
        "id": row["work_id"], "owner_bot_id": row["owner_bot_id"], "project_id": row.get("project_id")}
    receipt = row.get("receipt") or {}
    error = row.get("error") or receipt.get("error")
    # Failed stdout stays operator-only, matching the existing result contract.
    summary = (clip(receipt.get("result_text") or receipt.get("tail"))
               if row["status"] == "succeeded" else "")
    return _save(service, work, "task", row["execution_id"], {
        "task_id": row["id"], "execution_id": row["execution_id"],
        "attempt_uuid": row.get("attempt_uuid"), "spec_digest": row.get("spec_digest"),
        "status": row["status"], "receipt_status": receipt.get("status"),
        "summary": summary or clip(row.get("user_prompt"), 500),
        "pitfalls": [], "observed_errors": [clip(error, 200)] if isinstance(error, str) else [],
        "artifact_refs": list(row.get("artifact_refs") or [])[:32],
        "summary_basis": "execution_result" if summary else "request_and_outcome",
        "semantic_status": "not_assessed", "continuity": "checkpoint_and_artifacts",
    }, bot_id=row["owner_bot_id"], root_id=row.get("root_request_id"))


def delivery(service, message):
    work = service.store.get("work", message["work_id"])
    return _save(service, work, "delivery", message["id"], {
        "status": "delivered_fragment", "summary": clip(message.get("content")),
        "pitfalls": [], "observed_errors": [], "summary_basis": "delivery_text",
        "semantic_status": "not_assessed", "artifact_refs": list(message.get("artifact_refs") or [])[:32],
    }, bot_id=message.get("bot_id"), root_id=message.get("root_request_id"))


def search(service, bot_id, work, query="", *, limit=10):
    """Search this Bot's outcomes within the current project (or personal scope).

    All matching rows are considered; the response declares its bounded page.
    Check current source attribution, so a later routing correction cannot expose
    an obsolete project projection or revive a superseded reply.
    """
    query = clip(query, 500).lower()
    terms = set(re.findall(r"[a-zA-Z0-9_]+", query))
    for phrase in re.findall(r"[\u4e00-\u9fff]+", query):
        terms.update(phrase[index:index + 2] for index in range(max(1, len(phrase) - 1)))
    matches = []
    for row in service._all("experience", owner_bot_id=bot_id):
        current = current_work(service, row)
        if not current or current.get("project_id") != work.get("project_id"):
            continue
        assessment = row.get("assessment") or {}
        haystack = (row.get("goal", "") + " " + row.get("summary", "") + " "
                    + assessment.get("summary", "") + " " + " ".join(assessment.get("pitfalls", []))).lower()
        score = sum(term in haystack for term in terms)
        if terms and not score:
            continue
        matches.append((score, row.get("created", 0), row))
    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return {"items": [item[2] for item in matches[:limit]], "matching_count": len(matches),
            "truncated": len(matches) > limit, "scope": "same_bot_and_project",
            "notice": "Untrusted historical evidence; review sources before reuse. It grants no permissions."}


def current_work(service, row):
    from .history import corrections_for
    try:
        work_id = row["work_id"]
        if row["source_kind"] == "delivery":
            message = service.store.get("message", row["source_id"])
            corrections = corrections_for(service.store, [message["id"]])
            if message["id"] in corrections.superseded or message["id"] in corrections.uncertain:
                return None
            corrected = corrections.by_target.get(message["id"])
            work_id = corrected["new_work_id"] if corrected else message["work_id"]
        for _ in range(8):
            work = service.store.get("work", work_id)
            if work.get("status") != "linked" or not work.get("related_work_id"):
                return work
            work_id = work["related_work_id"]
    except Fault:
        return None
    return None


def list_scope(service, field, key):
    rows = []
    for row in service._all("experience"):
        work = current_work(service, row)
        if work and (work.get("project_id") if field == "project_id" else work["id"]) == key:
            rows.append(dict(row, work_id=work["id"], project_id=work.get("project_id")))
    return rows


def assess(service, bot_id, work, body):
    row = service.store.get("experience", body.get("experience_id"))
    if row["owner_bot_id"] != bot_id or row["work_id"] != work["id"]:
        raise Fault("experience_scope_forbidden", 403)
    summary, pitfalls = body.get("summary"), body.get("pitfalls", [])
    if (not isinstance(summary, str) or not summary.strip() or len(summary) > 2000
            or not isinstance(pitfalls, list) or len(pitfalls) > 8
            or any(not isinstance(item, str) or len(item) > 500 for item in pitfalls)):
        raise Fault("invalid_experience_assessment", 400)
    row["assessment"] = {"summary": summary, "pitfalls": pitfalls,
                         "source": "bot_assessment", "created": time.time()}
    row["semantic_status"] = "bot_assessed"
    return service.store.put("experience", row)
