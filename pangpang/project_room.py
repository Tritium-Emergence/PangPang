"""Project meeting-room membership and isolation helpers.

A project is an independent room. owner_bot_id is the lead. Existing
single-bot projects map to members={that bot}. Room transcripts are
indexed by work_id; 1:1 state and other rooms stay out of a room turn.
"""
from .store import Fault


MAX_MEMBERS = 32


def members(project):
    """Active membership list. A missing member_bot_ids field is the
    pre-room shape: the owner is the only member and the lead."""
    if not isinstance(project, dict):
        return []
    raw = project.get("member_bot_ids")
    if isinstance(raw, list) and raw:
        ids = []
        for item in raw:
            if isinstance(item, str) and item and item not in ids:
                ids.append(item)
        if ids:
            return ids
    owner = project.get("owner_bot_id")
    return [owner] if isinstance(owner, str) and owner else []


def is_member(project, bot_id):
    return bool(bot_id) and bot_id in members(project)


def lead_id(project):
    return (project or {}).get("owner_bot_id")


def is_room_work(work):
    return bool(work) and work.get("room") is True


def is_room_work_id(store, work_id):
    if not work_id:
        return False
    try:
        return is_room_work(store.get("work", work_id))
    except Fault:
        return False


def is_room_project(project):
    """A v1 meeting-room project, including one not yet entered."""
    if not project:
        return False
    if project.get("room_work_id"):
        return True
    return "member_bot_ids" in project


def acting_id(turn):
    if not turn:
        return None
    return turn.get("acting_bot_id") or turn.get("bot_id")


def is_lead_turn(turn, work):
    actor = acting_id(turn)
    return bool(actor) and actor == (work or {}).get("owner_bot_id")


def is_nominated_turn(turn, work):
    actor = acting_id(turn)
    return is_room_work(work) and bool(actor) and actor != work.get("owner_bot_id")


def lead_departed(service, project):
    """True when the lead Bot is missing or no longer active."""
    lead = lead_id(project)
    if not lead:
        return True
    try:
        bot = service.store.get("bot", lead)
    except Fault:
        return True
    return bot.get("lifecycle") != "active"


def room_closed(service, work, project=None):
    """A cancelled or lead-departed room must not start another nominee turn."""
    if not work:
        return True
    if work.get("cancel_requested") or work.get("status") in {
            "cancelled", "failed", "linked"}:
        return True
    if project is None and work.get("project_id"):
        try:
            project = service.store.get("project", work["project_id"])
        except Fault:
            return True
    return lead_departed(service, project)


def normalize_membership(service, body, default_bot_id):
    """Validate create-project members and lead. A single selected bot is the lead."""
    raw_members = body.get("member_bot_ids", body.get("members"))
    raw_lead = body.get("lead_bot_id") or body.get("owner_bot_id")
    if raw_members is None:
        member_ids = [default_bot_id] if default_bot_id else []
    elif not isinstance(raw_members, list):
        raise Fault("invalid_project_members", 400)
    else:
        member_ids = []
        for item in raw_members:
            if not isinstance(item, str) or not item:
                raise Fault("invalid_project_members", 400)
            if item not in member_ids:
                member_ids.append(item)
    if not member_ids:
        raise Fault("project_members_required", 400,
                    advice="A project must include at least one bot.")
    if len(member_ids) > MAX_MEMBERS:
        raise Fault("project_members_required", 400,
                    advice="A project may include at most %d bots." % MAX_MEMBERS)
    if raw_lead is not None and not isinstance(raw_lead, str):
        raise Fault("invalid_project_lead", 400)
    if raw_lead:
        lead = raw_lead
    elif len(member_ids) == 1:
        lead = member_ids[0]
    elif default_bot_id in member_ids:
        lead = default_bot_id
    else:
        raise Fault("project_lead_required", 400,
                    advice="Designate one member as the lead.")
    if lead not in member_ids:
        raise Fault("project_lead_not_member", 400,
                    advice="The lead must be one of the selected members.")
    for bot_id in member_ids:
        bot = service.active_bot(bot_id)
        if bot.get("lifecycle") != "active":
            raise Fault("bot_archived", 400)
    parent_id = body.get("parent_id", None)
    if parent_id is not None:
        if not isinstance(parent_id, str) or not parent_id.strip():
            raise Fault("invalid_parent_id", 400)
        parent_id = parent_id.strip()
    return lead, member_ids, parent_id


def assert_member(project, bot_id):
    if not is_member(project, bot_id):
        raise Fault("project_forbidden", 403)


def may_act_on_work(bot_id, work, project=None):
    """Owner of a normal Work, or a member acting inside a room Work."""
    if not bot_id or not work:
        return False
    if work.get("owner_bot_id") == bot_id:
        return True
    if is_room_work(work) and project is not None:
        return is_member(project, bot_id)
    return False


def same_scope(current, target):
    """A room turn reaches only its own room; a 1:1 turn never reaches a room."""
    if not current or not target:
        return False
    if is_room_work(current):
        return target.get("id") == current.get("id")
    return not is_room_work(target)


def allows_peer_exchange(source_work, target_work):
    """Peer messages never use a room as either endpoint."""
    if not source_work or not target_work:
        return False
    return not is_room_work(source_work) and not is_room_work(target_work)


def permission_public_id(task, request_id):
    """Stable token-safe selector for one task's executor-local request id."""
    request_id = str(request_id or "")
    task_id = (task or {}).get("id") or ""
    suffix = task_id.rsplit("-", 1)[-1][-12:] if task_id else ""
    if not suffix or not request_id:
        return request_id
    return f"{suffix}-{request_id}"


ROOM_FORBIDDEN_TOOLS = frozenset({
    "create_bot", "update_bot", "archive_bot", "setup_agent",
    "list_executors", "propose_executor", "rename_host",
    "delegate", "send_bot_message", "propose_state_patch",
    "read_state", "list_routines", "link_work",
    "create_routine", "update_routine", "pause_routine",
    "resume_routine", "run_routine_now"})


def task_principal(task):
    """The Bot that submitted a task is the authority principal for it."""
    if not task:
        return None
    return task.get("acting_bot_id") or task.get("owner_bot_id")
