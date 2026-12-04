"""User-set project status on the existing Project record.

Five explicit statuses. A project without a stored status reads as 进行中 and
is not rewritten until the user changes it. Every change appends one
`project_status_change` object (from, to, time, reason) in the same transaction
that writes the project. 完成 and 归档 can be reopened to the last status that
was not 完成 or 归档. Status never drives Work, attention, or room closure.
"""
import time

from .store import Fault, uid

STATUSES = ("进行中", "暂停", "阻塞", "完成", "归档")
TERMINAL = frozenset({"完成", "归档"})
DEFAULT_STATUS = "进行中"
HISTORY_KIND = "project_status_change"
REASON_LIMIT = 500


def effective_status(project):
    status = (project or {}).get("status")
    return status if status in STATUSES else DEFAULT_STATUS


def update_project_fields(store, project_id, *, updates=None, remove=()):
    """Apply a few fields to the stored project, re-reading it inside the write
    transaction so a stale in-memory copy cannot drop fields written meanwhile
    (for example the user-set status)."""
    with store.atomic():
        project = store.get("project", project_id)
        for key in remove:
            project.pop(key, None)
        if updates:
            project.update(updates)
        return store.put("project", project)


def _history(store, project_id):
    """Newest-first status changes for one project, across every page."""
    cursor = None
    while True:
        rows, cursor = store.find_page(HISTORY_KIND, cursor=cursor, limit=1000, newest=True, project_id=project_id)
        yield from rows
        if cursor is None:
            return


def last_pre_terminal_status(store, project_id):
    for row in _history(store, project_id):
        if row.get("to") in TERMINAL and row.get("from") in STATUSES and row.get("from") not in TERMINAL:
            return row["from"]
    return DEFAULT_STATUS


def _reason(body):
    reason = body.get("reason")
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise Fault("invalid_project_status_reason", 400)
    reason = reason.strip()
    if not reason:
        return None
    if len(reason) > REASON_LIMIT:
        raise Fault("invalid_project_status_reason", 400)
    return reason


def set_status(service, project_id, body):
    """Change a project's status. Caller must already be the authenticated user."""
    body = body or {}
    reopen = body.get("reopen") is True
    if reopen and "status" in body:
        raise Fault("invalid_project_status", 400)
    if not reopen and body.get("status") not in STATUSES:
        raise Fault("invalid_project_status", 400)
    reason = _reason(body)
    store = service.store
    with store.atomic():
        project = store.get("project", project_id)
        current = effective_status(project)
        if reopen:
            if current not in TERMINAL:
                raise Fault("project_not_reopenable", 409)
            target = last_pre_terminal_status(store, project_id)
        else:
            target = body["status"]
        if target == current and project.get("status") in STATUSES:
            return project
        change = {
            "id": uid("psc"),
            "project_id": project_id,
            "from": current,
            "to": target,
            "time": time.time(),
        }
        if reason is not None:
            change["reason"] = reason
        project["status"] = target
        saved = store.put("project", project)
        if target != current:
            store.put(HISTORY_KIND, change)
        return saved
