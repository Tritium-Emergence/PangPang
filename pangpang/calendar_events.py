"""Operator-owned calendar events. Wall-clock times are explicitly Asia/Shanghai.

All-day end dates are inclusive; timed ends are exclusive. Events are planning
records, independent of project target dates and executor scheduling.
"""
import datetime
import re

from .store import Fault, uid

KIND = "calendar_event"
ZONE = "Asia/Shanghai"


def _fields(service, body):
    if not isinstance(body, dict):
        raise Fault("invalid_calendar_event", 400)
    title, description = body.get("title"), body.get("description", "")
    all_day = body.get("all_day")
    if (not isinstance(title, str) or not title.strip() or len(title) > 200
            or not isinstance(description, str) or len(description) > 4000
            or type(all_day) is not bool):
        raise Fault("invalid_calendar_event", 400)
    pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}" + ("" if all_day else r"T[0-9]{2}:[0-9]{2}")
    start, end = body.get("start"), body.get("end")
    for value in (start, end):
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise Fault("invalid_calendar_time", 400)
        try:
            (datetime.date if all_day else datetime.datetime).fromisoformat(value)
        except ValueError:
            raise Fault("invalid_calendar_time", 400) from None
    if end < start or (not all_day and end == start):
        raise Fault("invalid_calendar_range", 400)
    project_id = body.get("project_id")
    if project_id is not None:
        if not isinstance(project_id, str) or not project_id:
            raise Fault("invalid_calendar_project", 400)
        service.store.get("project", project_id)
    return {"title": title.strip(), "description": description.strip(),
            "all_day": all_day, "start": start, "end": end,
            "timezone": ZONE, "project_id": project_id}


def list_events(service):
    # Page through the entire active set: a later event must not silently vanish
    # when the generic Store.find display cap is reached.
    rows, cursor = [], None
    while True:
        page, cursor = service.store.find_page(KIND, cursor=cursor, deleted=False, limit=1000)
        rows.extend(page)
        if cursor is None:
            return rows


def save(service, body, event_id=None):
    with service.store.atomic():
        fields = _fields(service, body)
        if event_id is None:
            return service.store.put(KIND, {"id": uid("event"), "deleted": False, **fields})
        event = service.store.get(KIND, event_id)
        if event.get("deleted"):
            raise Fault("not_found", 404)
        revision = body.get("revision")
        if type(revision) is not int or revision < 1:
            raise Fault("calendar_revision_required", 400)
        return service.store.put(KIND, {**event, **fields}, expected=revision)


def delete(service, event_id, body):
    if not isinstance(body, dict):
        raise Fault("invalid_calendar_event", 400)
    revision = body.get("revision")
    if type(revision) is not int or revision < 1:
        raise Fault("calendar_revision_required", 400)
    with service.store.atomic():
        event = service.store.get(KIND, event_id)
        if event.get("deleted"):
            raise Fault("not_found", 404)
        service.store.put(KIND, {**event, "deleted": True}, expected=revision)
        return {"deleted": True, "id": event_id}
