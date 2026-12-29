"""Same-origin, authenticated Web console and bounded REST/SSE surface."""
import gzip
import hmac
import json
import mimetypes
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, quote

from .store import EVENT_PAGE_SIZE, Fault, encode, uid
from .execution import artifact_bytes
from .activity import annotate_snapshot_tasks, task_reachability
from .attention import project, work_progress_phase
from .logs import get_logger

log = get_logger("http")


SENSITIVE_CONFIG_KEYS = {"credential_hash", "credential_env", "credential_ref", "secret_refs", "vault_path"}
ARTIFACT_PREVIEW_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp",
                          "audio/mpeg", "audio/wav", "audio/x-wav", "audio/ogg", "audio/flac",
                          "video/mp4", "video/webm", "video/ogg", "application/pdf"}


def accepts_gzip(header):
    """Require an explicit gzip offer with a nonzero quality."""
    for item in header.lower().split(","):
        coding, sep, weight = item.partition(";")
        if coding.strip() != "gzip":
            continue
        if not sep:
            return True
        q = re.fullmatch(r"q\s*=\s*(0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)", weight.strip())
        return bool(q and float(q[1]) > 0)
    return False


def stream_deltas_requested(query):
    """Suffix frames are opt-in. A client that does not ask still receives `text`."""
    return ((query or {}).get("deltas") or []) == ["1"]


def live_stream_frame(turn_id, entry, sent_text, sent_rev, *, deltas=False):
    """One UI stream payload. The default frame is the full text, which is what an
    already-open page reads. A caller that set deltas=1 receives a suffix when this
    connection already holds the prefix. Durable truth stays on the snapshot."""
    text = entry.get("text") or ""
    rev = entry.get("rev")
    if deltas and sent_text and text.startswith(sent_text):
        frame = {"turn_id": turn_id, "rev": rev, "delta": text[len(sent_text):], "base_rev": sent_rev}
    else:
        frame = {"turn_id": turn_id, "rev": rev, "text": text}
    # The speaker is the turn's acting Bot, already stored on the delta entry.
    # The UI must not invent a lead (or any other) author when this is absent.
    if entry.get("bot_id"):
        frame["bot_id"] = entry["bot_id"]
    return frame


def public_config(value):
    """Return Web-safe configuration metadata without credential material or references."""
    if isinstance(value, dict):
        return {k: public_config(v) for k, v in value.items() if k not in SENSITIVE_CONFIG_KEYS}
    if isinstance(value, list):
        return [public_config(v) for v in value]
    return value


def project_host(host):
    """Public host row plus scheduling limits for the devices page."""
    from .host_limits import limits_view
    row = public_config(host)
    if isinstance(row, dict):
        row = dict(row)
        row["limits"] = limits_view(host if isinstance(host, dict) else {})
    return row


def project_hosts(hosts):
    return [project_host(h) for h in hosts]


def _annotate_snapshot_work(work, states, fact_tasks, complete):
    """Group the full fact union once, including tasks outside the display page."""
    by_work = {}
    for task in fact_tasks:
        if task.get("reachability"):
            by_work.setdefault(task.get("work_id"), []).append(task)
    for w in work:
        w["attention"] = states.get(w["id"], "settled" if complete else "unknown")
        phase = work_progress_phase(w, by_work.get(w["id"]))
        if phase:
            w["progress_phase"] = phase


def _send_chat(service, path, bot_id, body, key):
    # Serialize by the inner send identity across HTTP path aliases. The
    # journals enforce payload conflicts. Neither the wait nor classification
    # holds a database transaction, and the lock is released before socket I/O.
    scope = "http:" + path
    journal_body = service._idempotent_message(body)
    with service.chat_send_lock(bot_id, key):
        committed = service.store.once_lookup(scope, key, journal_body)
        if committed is not None:
            return committed
        # Only explicit continue_work_id is authoritative. Old clients used
        # work_id for tab focus, so demote it before checking the inner journal.
        normalized = dict(body)
        legacy_work = normalized.pop("work_id", None)
        if legacy_work and not normalized.get("work_hint_id"):
            normalized["work_hint_id"] = legacy_work
        inner = service.store.once_lookup(
            "send:" + bot_id, key, service._idempotent_message(normalized))
        if inner is not None:
            return service.store.journal_once(scope, key, journal_body, inner)
        routing = service.resolve_continuation(bot_id, normalized)
        return service.store.once(scope, key, journal_body,
                                  lambda: service.send(bot_id, normalized, key, routing=routing))


def serve(service, token, host="127.0.0.1", port=8790, origin=None):
    if len(token) < 24:
        raise Fault("token_must_be_at_least_24_characters")
    origin = origin or f"http://{host}:{port}"
    sessions, failures = {}, {}
    auth_lock = threading.Lock()
    web = Path(__file__).parent / "web"

    def cleanup_auth_state(now):
        """Bound in-memory auth bookkeeping; caller must hold auth_lock."""
        for sid, expiry in list(sessions.items()):
            if expiry <= now:
                sessions.pop(sid, None)
        for key, values in list(failures.items()):
            recent = [t for t in values if now - t < 60]
            if recent:
                failures[key] = recent[-10:]
            else:
                failures.pop(key, None)
        if len(sessions) > 512:
            for sid, _ in sorted(sessions.items(), key=lambda item: item[1])[:len(sessions) - 512]:
                sessions.pop(sid, None)
        if len(failures) > 256:
            oldest = sorted(failures, key=lambda key: failures[key][-1] if failures[key] else 0)
            for key in oldest[:len(failures) - 256]:
                failures.pop(key, None)

    stopping = threading.Event()

    def wake_streams():
        service.event_changes.notify()
        service.live_changes.notify()

    class Server(ThreadingHTTPServer):
        def shutdown(self):
            stopping.set()
            wake_streams()
            super().shutdown()

        def server_close(self):
            stopping.set()
            wake_streams()
            super().server_close()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        # Headers and body are separate writes. Do not hold a short body for
        # the peer's delayed ACK of the headers on a reused connection.
        disable_nagle_algorithm = True

        def log_message(self, *args):
            pass

        def security_headers(self, csp=None):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", csp or "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.send_header("Referrer-Policy", "no-referrer")

        def respond(self, value, status=200, cookie=None, media="application/json; charset=utf-8", download=None, csp=None, compress_read=False):
            data = value if isinstance(value, bytes) else encode(value).encode()
            path = urlsplit(self.path).path
            # Only opt in selected authenticated reads at their GET call sites.
            # Credential responses, errors, mutations and downloads stay excluded.
            compressible = status == 200 and len(data) >= 1024 and (compress_read or path in {
                "/", "/app.js", "/app.css", "/api/v1/setup/model-catalog", "/api/v1/snapshot"})
            compressed = compressible and accepts_gzip(",".join(self.headers.get_all("Accept-Encoding", [])))
            if compressed:
                data = gzip.compress(data, compresslevel=6 if path == "/api/v1/snapshot" else 1)
            self.send_response(status)
            self.security_headers(csp)
            self.send_header("Content-Type", media)
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            if compressible:
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(data)))
            if download is not None:
                # R1: untrusted artifacts never render/execute in the admin origin.
                # Force download and strip any same-origin script/exec capability.
                self.send_header("Content-Disposition", "attachment; filename=\"download\"; filename*=UTF-8''" + quote(download, safe=""))
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(data)

        def body(self, limit=256 * 1024):
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise Fault("invalid_content_length", 400)
            if size < 0 or size > limit:
                self.close_connection = True
                raise Fault("body_too_large", 413)
            try:
                result = json.loads(self.rfile.read(size) or b"{}")
            except ValueError:
                raise Fault("invalid_json", 400)
            if not isinstance(result, dict):
                raise Fault("json_object_required", 400)
            return result

        def authenticate(self, mutation=False):
            if self.headers.get("Host") != urlsplit(origin).netloc:
                raise Fault("host_rejected", 403)
            supplied_origin = self.headers.get("Origin")
            if supplied_origin and supplied_origin != origin:
                raise Fault("origin_rejected", 403)
            self.session_id = None
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:], token):
                return
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get("Cookie", ""))
                sid = cookie["pangpang"].value if "pangpang" in cookie else ""
            except Exception:
                sid = ""
            with auth_lock:
                now = time.time()
                cleanup_auth_state(now)
                expires = sessions.get(sid, 0)
            if expires <= time.time():
                raise Fault("login_required", 401)
            if mutation and supplied_origin != origin:
                raise Fault("origin_required", 403)
            self.session_id = sid

        def do_GET(self):
            try:
                path = urlsplit(self.path).path
                if path in {"/", "/app.js", "/app.css", "/setup.js"}:
                    if self.headers.get("Host") != urlsplit(origin).netloc:
                        raise Fault("host_rejected", 403)
                    name, media = {"/": ("index.html", "text/html; charset=utf-8"),
                                   "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                                   "/app.css": ("app.css", "text/css; charset=utf-8"),
                                   "/setup.js": ("setup.js", "text/javascript; charset=utf-8")}[path]
                    self.respond((web / name).read_bytes(), media=media)
                    return
                self.authenticate()
                parts = path.removeprefix("/api/v1/").strip("/").split("/")
                query = parse_qs(urlsplit(self.path).query)
                if path == "/api/v1/events":
                    self.events(query)
                    return
                if len(parts) == 3 and parts[0] == "bots" and parts[2] == "stream":
                    self.live_stream(query, bot_id=parts[1])
                    return
                if len(parts) == 3 and parts[0] == "projects" and parts[2] == "stream":
                    self.live_stream(query, project_id=parts[1])
                    return
                if path == "/api/v1/diagnostics":
                    # Operator-only observability aggregation. authenticate()
                    # above already gated this to the logged-in operator; a Bot has
                    # no HTTP session and cannot reach it.
                    self.respond(service.diagnostics())
                    return
                if len(parts) == 3 and parts[0] == "setup" and parts[2] == "secret-target":
                    self.respond(service.onboarding.secret_target(parts[1]))
                    return
                if parts == ["setup", "coordinator-env", "target"]:
                    names = query.get("name") or []
                    if len(names) != 1:
                        raise Fault("coordinator_env_not_allowlisted", 400)
                    self.respond(service.onboarding.coordinator_env_target(names[0]))
                    return
                if path == "/api/v1/snapshot":
                    # Snapshot is dashboard state, not transcript export. Pulling
                    # 1000 full Turn JSON blobs used to deserialize every model
                    # history under Store.lock only to drop history in public_turn().
                    # Keep a bounded recent window plus all live turns, and remove
                    # history in SQLite before Python JSON parsing.
                    recent_turns = service.store.find(
                        "turn", newest=True, limit=200, omit=("history",))
                    live_turns = []
                    trunc_turns = False
                    for status in ("queued", "running", "blocked"):
                        page = service.store.find(
                            "turn", status=status, limit=1000, omit=("history",))
                        live_turns.extend(page)
                        trunc_turns = trunc_turns or len(page) >= 1000
                    turns_by_id = {t["id"]: t for t in recent_turns}
                    turns_by_id.update({t["id"]: t for t in live_turns})
                    public_turns = sorted(
                        (self.public_turn(t) for t in turns_by_id.values()),
                        key=lambda t: (t.get("created", 0), t.get("id", "")))
                    # completeness WITHOUT the performance regression:
                    # read live attention facts in BOUNDED single-status index pages
                    # (objects_status) — NOT a full keyset drain of the whole backlog
                    # (that made this hot /snapshot path O(live backlog) with unbounded
                    # payload). One newest page per status proves completeness up to the
                    # cap; if any single live domain exceeds the cap the summary is
                    # flagged incomplete (counts are lower bounds) rather than reading
                    # the whole book or pretending absence == settled (RCB fail-closed).
                    LIVE_CAP = 1000
                    def live_page(kind, statuses):
                        rows, truncated = {}, False
                        for status in statuses:
                            page, cursor = service.store.find_page(kind, status=status, limit=LIVE_CAP, newest=True)
                            for o in page:
                                rows.setdefault(o["id"], o)
                            truncated = truncated or cursor is not None
                        return list(rows.values()), truncated
                    def union(display, extra):
                        by_id = {o["id"]: o for o in display}
                        for o in extra:
                            by_id.setdefault(o["id"], o)
                        return sorted(by_id.values(), key=lambda o: (o.get("created", 0), o.get("id", "")))
                    # Shipped payload stays at the original bounded display windows.
                    # A full page sets a cursor even when the book is exactly that
                    # long, so the client treats it as possibly incomplete.
                    work_rows, work_cursor = service.store.find_page("work", limit=1000, newest=True)
                    work = list(reversed(work_rows))
                    tasks = list(reversed(service.store.find("task", newest=True, limit=1000)))
                    exchanges = list(reversed(service.store.find("exchange", newest=True, limit=500)))
                    notifications = list(reversed(service.store.find("notification", newest=True, limit=500)))
                    claims, claims_cursor = service.store.find_page("claim", status="unknown", limit=1000, newest=True)
                    routine_page, routine_cursor = service.store.find_page("routine", limit=1000, newest=True)
                    routines = [service.routine_review(r) for r in routine_page]
                    proposal_page, proposal_cursor = service.store.find_page(
                        "bot_proposal", approval_state="pending", limit=1000, newest=True)
                    bot_proposals = [service.bot_proposal_review(p) for p in proposal_page]
                    # Fact sets for the projection: the bounded display window UNION one
                    # bounded newest live page per status, so a live Work/Task/Exchange
                    # evicted from the display window is still seen (complete up to cap).
                    live_work, trunc_work = live_page("work", ("active", "waiting", "blocked"))
                    live_tasks, trunc_tasks = live_page("task", ("queued", "running", "starting",
                                                                 "cancel_requested", "unknown", "awaiting_approval"))
                    live_exch, trunc_exch = live_page("exchange", ("pending",))
                    unread, unread_cursor = service.store.find_page("notification", read=False, limit=1000, newest=True)
                    complete = not (trunc_work or trunc_tasks or trunc_exch or trunc_turns
                                    or claims_cursor is not None or unread_cursor is not None
                                    or routine_cursor is not None or proposal_cursor is not None)
                    #: server owns the deterministic projection; the client only
                    # renders it (RCB). Projection reads the bounded fact sets above.
                    # `complete` propagates to BOTH the summary AND per-Work attention:
                    # when a live domain was truncated, a Work we cannot prove idle is
                    # reported `unknown` (fail-closed) instead of a false `settled`.
                    fact_tasks = union(tasks, live_tasks)
                    # Activity file reads stay on the display window. Reachability
                    # is broker online only, so the live union can carry the same
                    # sentence without opening run logs.
                    annotate_snapshot_tasks(service, tasks)
                    for task in fact_tasks:
                        if isinstance(task, dict) and not task.get("reachability"):
                            fact = task_reachability(service, task, task.get("activity"))
                            if fact:
                                task["reachability"] = fact
                    states, attention_summary = project(
                        union(work, live_work), public_turns, fact_tasks,
                        union(exchanges, live_exch), routines, unread, claims,
                        now=time.time(), complete=complete,
                        notifications_complete=unread_cursor is None,
                        bot_proposals=bot_proposals)
                    _annotate_snapshot_work(work, states, fact_tasks, complete)
                    from .install_git import install_identity
                    self.respond({"setup": service.onboarding.status(), "bots": service.store.find("bot"),
                                  "work": work,
                                  "work_window": {"limit": 1000, "truncated": work_cursor is not None},
                                  "tasks": tasks,
                                  "turns": public_turns,
                                  "artifacts": list(reversed(service.store.find("artifact", newest=True, limit=1000))),
                                  "claims": claims,
                                  "projects": service.store.find("project", limit=1000),
                                  "calendar_events": service.calendar_events(),
                                  "routines": routines,
                                  "bot_proposals": bot_proposals,
                                  "routine_runs": list(reversed(service.store.find("routine_run", newest=True, limit=200))),
                                  "notifications": notifications,
                                  "exchanges": exchanges,
                                  "attention_summary": attention_summary,
                                  "cloud_build": dict(install_identity(), boot_id=service.boot_id),
                                  "devices": service.broker.devices(),
                                  "hosts": project_hosts(list(service.execution.hosts.values())),
                                  "installations": public_config(list(service.execution.installations.values())),
                                  "models": [{"id": p["id"], "model": p.get("model", ""), "configured": bool(p.get("endpoint")),
                                              "context_window_tokens": p.get("context_window_tokens")}
                                             for p in service.profiles.values()],
                                  "probes": service.store.find("probe"),
                                  "dreaming": service.dreaming_view()})
                    return
                if path == "/api/v1/setup/model-history":
                    self.respond({"entries": service.onboarding.model_history()}); return
                if path == "/api/v1/setup/model-catalog":
                    from .model_config import operator_catalog, parse_context_window, custom_output_bounds
                    # A context-window query only needs the custom bounds. The full
                    # catalog is the picker payload and stays on the unfiltered GET.
                    # The default parser drops a blank value, so "context_window_tokens="
                    # has to be read with blanks kept or it falls through to that catalog.
                    window_query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    if "context_window_tokens" in window_query:
                        asked = parse_context_window((window_query.get("context_window_tokens") or [None])[0])
                        if asked is None:
                            raise Fault("invalid_context_window", 400)
                        self.respond({"custom": custom_output_bounds(asked)})
                        return
                    live = next(iter(service.profiles.values()), {}).get("context_window_tokens")
                    self.respond(operator_catalog(live, picker=query.get("view") == ["picker"]))
                    return
                if path == "/api/v1/settings":
                    self.respond(public_config(service.config)); return
                if parts == ["dreaming"]:
                    self.respond(service.dreaming_view()); return
                if parts == ["hosts"]:
                    self.respond(project_hosts(list(service.execution.hosts.values()))); return
                if parts == ["projects"]:
                    self.respond(service.store.find("project")); return
                if parts == ["knowledge-connections"]:
                    self.respond(service._all("knowledge_connection")); return
                if parts == ["execution-options"]:
                    from .project_execution import TEMPLATES
                    self.respond({"templates": [{"id": k, **v} for k, v in TEMPLATES.items()],
                                  "knowledge_connections": service._all("knowledge_connection")}); return
                if len(parts) == 3 and parts[0] in {"projects", "works"} and parts[2] == "execution":
                    from .project_execution import view as execution_view
                    self.respond(execution_view(service, parts[0], parts[1], offset=int(query.get("offset", [0])[0]))); return
                if parts == ["calendar-events"]:
                    self.respond(service.calendar_events()); return
                if parts == ["work-calendar"]:
                    from .work_calendar import query as work_calendar_query
                    self.respond(work_calendar_query(service, query), compress_read=True); return
                if len(parts) == 3 and parts[0] in {"projects", "bots"} and parts[2] == "messages":
                    page = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                    before = page.get("before", [None])
                    if len(before) != 1 or before[0] == "" or ("before" in page and "offset" in page):
                        raise Fault("invalid_message_cursor", 400)
                    read = service.list_project_messages if parts[0] == "projects" else service.list_bot_messages
                    result = read(parts[1], offset=query.get("offset", [0])[0],
                                  limit=query.get("limit", [200])[0], before=before[0])
                    self.respond(result, compress_read=True); return
                if parts == ["routines"]:
                    self.respond([service.routine_review(r) for r in service.store.find("routine")]); return
                if len(parts) == 3 and parts[0] == "hosts" and parts[2] == "executors":
                    self.respond(public_config([e for e in service.execution.installations.values() if e["host_id"] == parts[1]])); return
                if len(parts) == 3 and parts[0] == "turns" and parts[2] == "context":
                    turn = service.store.get("turn", parts[1])
                    self.respond({"messages": turn["history"], "metrics": turn.get("context_metrics"), "usage": turn.get("usage")}); return
                if len(parts) == 3 and parts[0] == "turns" and parts[2] == "retry":
                    self.respond(service.turn_retry_status(parts[1])); return
                if len(parts) == 3 and parts[0] == "bots" and parts[2] == "state":
                    service.bot(parts[1])
                    self.respond(service.store.get("state", parts[1])); return
                if parts == ["artifacts"]:
                    # Long-lived artifact browser: bounded server keyset pagination.
                    # /snapshot intentionally stays bounded; this read view lets the
                    # UI traverse canonical Artifact rows without OFFSET/full-history
                    # materialization. Cursor identity is an immutable Artifact id.
                    limit = min(100, max(1, int(query.get("limit", [20])[0])))
                    cursor_id = (query.get("cursor") or [None])[0]
                    cursor = service.store.keyset("artifact", cursor_id) if cursor_id else None
                    rows, _ = service.store.find_page("artifact", cursor=cursor, limit=limit + 1, newest=True)
                    more = len(rows) > limit
                    rows = rows[:limit]
                    self.respond({"items": rows, "next_cursor": rows[-1]["id"] if more and rows else None})
                    return
                if len(parts) == 2 and parts[0] == "artifacts":
                    artifact = service.store.get("artifact", parts[1])
                    if "download" in query:
                        data = service.execution.read_artifact(artifact)
                        raw = artifact_bytes(artifact, data)
                        # R1: an artifact is untrusted data, never admin-origin code.
                        # Finite preview exceptions preserve the existing media/PDF
                        # UI. PDF is not claimed to be free of active content; public
                        # deployments still require the isolation acceptance checks.
                        from .service import artifact_display_name
                        name = artifact_display_name(artifact)
                        safe = "".join(c for c in name if c.isprintable() and c not in '"\\/:*?<>|\r\n')[:120] or "download"
                        guessed = mimetypes.guess_type(name)[0] or ""
                        if guessed in ARTIFACT_PREVIEW_TYPES:
                            self.respond(raw, media=guessed, csp="default-src 'none'; sandbox")
                        else:
                            self.respond(raw, media="application/octet-stream",
                                         download=safe, csp="default-src 'none'; sandbox")
                    else:
                        self.respond(artifact)
                    return
                if parts == ["work"] and query.get("newest") == ["1"]:
                    try:
                        limit = int((query.get("limit") or ["10"])[0])
                    except (TypeError, ValueError):
                        raise Fault("invalid_work_page", 400)
                    limit = min(50, max(1, limit))
                    after_id = (query.get("after") or [None])[0]
                    cursor = None
                    if after_id:
                        if not isinstance(after_id, str):
                            raise Fault("invalid_work_page", 400)
                        cursor = (service.store.object_created("work", after_id), after_id)
                    rows, nxt = service.store.find_page("work", cursor=cursor, limit=limit, newest=True)
                    self.respond({"items": rows, "next_after": nxt[1] if nxt else None})
                    return
                kind = {"bots": "bot", "tasks": "task", "work": "work", "routines": "routine",
                        "notifications": "notification", "exchanges": "exchange"}.get(parts[0])
                if kind:
                    result = service.store.get(kind, parts[1]) if len(parts) == 2 else service.store.find(kind, after=int(query.get("offset", [0])[0]))
                    if kind == "routine":
                        result = service.routine_review(result) if isinstance(result, dict) else [service.routine_review(r) for r in result]
                    self.respond(result)
                    return
                raise Fault("not_found", 404)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
            except Exception as error:
                if getattr(self, "_streaming", False):
                    if not isinstance(error, TimeoutError):
                        log.exception("stream interrupted")
                    return  # Never append a second HTTP response to an SSE body.
                self.error(error)

        @staticmethod
        def public_turn(turn):
            return {k: v for k, v in turn.items() if k != "history"}

        @staticmethod
        def event_cursor(header, query):
            """Explicit SSE cursor, or None when absent/invalid. Absent is NOT 0:
            0 is a legal cursor (empty event log); absent means 'reset'."""
            raw = header if header not in (None, "") else (query.get("after") or [None])[0]
            try:
                cursor = int(raw)
            except (TypeError, ValueError):
                return None
            return cursor if cursor >= 0 else None

        def stream_open(self):
            if stopping.is_set():
                return False
            if self.session_id is None:  # bearer
                return True
            with auth_lock:
                return sessions.get(self.session_id, 0) > time.time()

        def stream_updates(self, signal, *, live_sent=None):
            self.connection.settimeout(5)  # bounded write to a slow or stalled reader
            self.send_response(200)
            self.security_headers()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.close_connection = self._streaming = True
            self.end_headers()
            self.wfile.write(b"retry: 1000\n\n")
            heartbeat = time.monotonic() + 5
            previous_version = None
            coalesce_until = None
            while True:
                # Capture before reading. A change racing the read makes wait
                # return immediately. Each tab has its own cursor.
                version = signal.version()
                if not self.stream_open():
                    return
                yield
                now = time.monotonic()
                # A nonempty initial replay also counts. Charge every live
                # wake (even another bot's), but never an idle heartbeat.
                if live_sent is not None:
                    replay = previous_version is None and live_sent
                    if replay or (previous_version is not None and previous_version != version):
                        coalesce_until = now + .12
                    previous_version = version
                if now >= heartbeat:
                    self.wfile.write(b": heartbeat\n\n")
                    heartbeat = now + 5
                self.wfile.flush()
                changed = signal.wait(version, heartbeat - now)
                # Only bypass the delay on an idle live stream. Keep the
                # full batching window for bursts and all durable events.
                if changed and (live_sent is None or (
                        coalesce_until is not None and time.monotonic() <= coalesce_until)):
                    stopping.wait(.12)

        def events(self, query):
            after = self.event_cursor(self.headers.get("Last-Event-ID"), query)
            floor, head = service.store.event_bounds()
            reset = after is None or after > head or after < floor - 1
            for _ in self.stream_updates(service.event_changes):
                if reset:
                    after, reset = head, False
                    self.wfile.write(f"id: {head}\ndata: {encode({'type': 'reset'})}\n\n".encode())
                while True:
                    rows = service.store.events(after)
                    if rows and rows[0]["seq"] != after + 1:
                        # Retention overtook an already connected slow reader.
                        _, head = service.store.event_bounds()
                        if not self.stream_open():
                            return
                        after = head
                        self.wfile.write(f"id: {head}\ndata: {encode({'type': 'reset'})}\n\n".encode())
                        break
                    for row in rows:
                        if not self.stream_open():
                            return
                        self.wfile.write(f"id: {row['seq']}\ndata: {encode(row)}\n\n".encode())
                        after = row["seq"]
                    if len(rows) < EVENT_PAGE_SIZE:
                        break

        def live_stream(self, query, *, bot_id=None, project_id=None):
            """Ephemeral frames are isolated from durable invalidations."""
            def room():
                return service._bound_room_work(service.store.get("project", project_id))

            work = room() if project_id is not None else None
            sent = {}
            deltas = stream_deltas_requested(query)
            for _ in self.stream_updates(service.live_changes, live_sent=sent):
                if project_id is not None:
                    # Recheck after sampling the signal: the first write can race subscription.
                    work = work or room()
                    snap = service.snapshot_deltas(work_id=work["id"]) if work else {}
                else:
                    snap = service.snapshot_deltas(bot_id)
                # Drop expired attempts and their text even on a long-lived tab.
                for key in sent.keys() - snap.keys():
                    del sent[key]
                for key, entry in snap.items():
                    if not self.stream_open():
                        return
                    turn_id = key[0]
                    prior = sent.get(key, {"rev": -1, "done": False, "text": ""})
                    if entry["rev"] > prior["rev"]:
                        payload = live_stream_frame(turn_id, entry, prior["text"], prior["rev"], deltas=deltas)
                        self.wfile.write(f"data: {encode(payload)}\n\n".encode())
                        prior.update(rev=entry["rev"], text=entry.get("text") or "")
                    if entry.get("done") and not prior["done"]:
                        self.wfile.write(f"data: {encode({'turn_id': turn_id, 'done': True})}\n\n".encode())
                        prior["done"] = True
                    sent[key] = prior

        def do_POST(self):
            try:
                path = urlsplit(self.path).path
                if path == "/api/v1/pair":
                    if self.headers.get("Host") != urlsplit(origin).netloc or self.headers.get("Origin"):
                        raise Fault("device_origin_rejected", 403)
                    with auth_lock:
                        now = time.time(); cleanup_auth_state(now)
                        ip = "pair:" + self.client_address[0]
                        attempts = failures.get(ip, [])
                        if len(attempts) >= 10:
                            raise Fault("pairing_rate_limited", 429)
                        failures[ip] = (attempts + [now])[-10:]
                    self.respond(service.onboarding.pair(self.body(16384))); return
                if path == "/api/v1/connector/sync":
                    if self.headers.get("Host") != urlsplit(origin).netloc or self.headers.get("Origin"):
                        raise Fault("device_origin_rejected", 403)
                    host_id = service.broker.authenticate(self.headers.get("X-PangPang-Host", ""), self.headers.get("Authorization", ""))
                    self.respond(service.broker.sync(host_id, self.body(12 * 1024 * 1024))); return
                if path == "/api/v1/login":
                    if self.headers.get("Host") != urlsplit(origin).netloc or self.headers.get("Origin") != origin:
                        raise Fault("origin_rejected", 403)
                    body = self.body(); ip = self.client_address[0]
                    with auth_lock:
                        now = time.time(); cleanup_auth_state(now)
                        attempts = failures.get(ip, [])
                        if len(attempts) >= 5:
                            raise Fault("login_rate_limited", 429)
                        if not hmac.compare_digest(str(body.get("token", "")), token):
                            failures[ip] = (attempts + [now])[-5:]
                            raise Fault("invalid_login", 401)
                        sid = secrets.token_urlsafe(32)
                        sessions[sid] = now + 43200
                        cleanup_auth_state(now)
                    self.respond({"ok": True}, cookie=f"pangpang={sid}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200" + ("; Secure" if origin.startswith("https:") else "")); return
                self.authenticate(mutation=True)
                # A chat upload carries one file (<= 8 MiB) as base64; every other
                # mutation keeps the small default bound.
                upload = path.startswith("/api/v1/bots/") and path.endswith("/uploads")
                body = self.body(12 * 1024 * 1024 if upload else 256 * 1024)
                parts = path.removeprefix("/api/v1/").strip("/").split("/")
                if path == "/api/v1/logout":
                    cookie = SimpleCookie(self.headers.get("Cookie", ""))
                    if "pangpang" in cookie:
                        with auth_lock:
                            sessions.pop(cookie["pangpang"].value, None)
                        wake_streams()
                    self.respond({"ok": True}, cookie="pangpang=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"); return
                if parts == ["setup", "model-history", "forget"]:
                    self.respond({"entries": service.onboarding.forget_model(body.get("id"))}); return
                if parts == ["setup", "model"]:
                    self.respond(service.onboarding.model(body)); return
                if parts == ["setup", "model-key", "revoke"]:
                    self.respond(service.onboarding.revoke_model_key()); return
                if parts == ["setup", "coordinator-env"]:
                    self.respond(service.onboarding.set_coordinator_env(body)); return
                if parts == ["setup", "coordinator-env", "clear"]:
                    self.respond(service.onboarding.clear_coordinator_env(body)); return
                if parts == ["setup", "upgrade-plan"]:
                    self.respond(service.cloud_upgrade_plan()); return
                if parts == ["setup", "upgrade"]:
                    self.respond(service.cloud_upgrade(body)); return
                if parts == ["devices", "upgrade"]:
                    # Authenticated operator, transaction-free like one device.
                    self.respond(service.upgrade_all_devices(body)); return
                if parts == ["setup", "pairing"]:
                    self.respond(service.onboarding.pairing_code()); return
                if parts == ["setup", "local-builtins", "scan"]:
                    self.respond(service.onboarding.scan_local_builtins()); return
                if parts == ["setup", "local-builtins", "stage"]:
                    self.respond(service.onboarding.stage_local_builtin(body.get("adapter"), cwd=body.get("cwd"))); return
                if len(parts) == 3 and parts[0] == "setup":
                    if parts[2] == "approve":
                        self.respond(service.onboarding.approve(parts[1], body)); return
                    if parts[2] == "deny":
                        self.respond(service.onboarding.deny(parts[1])); return
                    if parts[2] == "secret":
                        self.respond(service.onboarding.secret(parts[1], body)); return
                key = self.headers.get("Idempotency-Key")
                if len(parts) == 3 and parts[0] == "bots" and parts[2] == "messages":
                    self.respond(_send_chat(service, path, parts[1], body, key))
                    return
                installation_config = [None]
                def action():
                    if parts == ["settings"]:
                        raise Fault("use_guided_model_and_conversational_setup", 410)
                    if parts == ["dreaming"]:
                        return service.set_dreaming(body)
                    if parts == ["setup", "request"]:
                        return service.onboarding.operator_request(body)
                    if len(parts) == 3 and parts[0] == "devices" and parts[2] == "revoke":
                        return service.broker.revoke(parts[1])
                    if len(parts) == 3 and parts[0] == "devices" and parts[2] == "upgrade":
                        return service.device_upgrade(parts[1], body)
                    if len(parts) == 3 and parts[0] == "hosts" and parts[2] == "execution-level":
                        return service.set_host_execution_level(parts[1], body)
                    if len(parts) == 3 and parts[0] == "hosts" and parts[2] == "limits":
                        return service.set_host_limits(parts[1], body)
                    if len(parts) == 3 and parts[0] == "hosts" and parts[2] == "file-receive":
                        return service.set_host_file_receive(parts[1], body)
                    if parts == ["bots"]:
                        return service.create_bot(body)
                    if parts == ["projects"]:
                        return service.create_project(body.get("bot_id") or body.get("lead_bot_id"), body)
                    if parts == ["knowledge-connections"] or len(parts) == 2 and parts[0] == "knowledge-connections":
                        from .knowledge import save as save_knowledge_connection
                        return save_knowledge_connection(service, body, parts[1] if len(parts) == 2 else None)
                    if parts == ["calendar-events"]:
                        return service.save_calendar_event(body)
                    if parts == ["routines"]:
                        return service.create_routine("bot-main", body, future_required=True)
                    if len(parts) == 2 and parts[0] == "calendar-events":
                        return service.save_calendar_event(body, parts[1])
                    if len(parts) == 3 and parts[0] == "calendar-events" and parts[2] == "delete":
                        return service.delete_calendar_event(parts[1], body)
                    if len(parts) == 3 and parts[0] == "projects" and parts[2] == "messages":
                        return service.send_project(parts[1], body, key)
                    if len(parts) == 3 and parts[0] == "projects" and parts[2] == "status":
                        # Reached only after authenticate(mutation=True): the operator
                        # console. Body fields never identify the actor.
                        return service.set_project_status(parts[1], body)
                    if len(parts) == 3 and parts[0] == "projects" and parts[2] == "target-date":
                        # Same gate as status: operator console login only.
                        return service.set_project_target_date(parts[1], body)
                    if len(parts) == 3 and parts[0] == "projects" and parts[2] == "rollback-memory":
                        if not key:
                            raise Fault("idempotency_key_required", 400)
                        return service.rollback_dream_memory(parts[1], key)
                    if len(parts) == 3 and parts[0] == "bots":
                        bot_id, verb = parts[1:]
                        if verb == "update": return service.update_bot(bot_id, body)
                        if verb == "archive": return service.archive(bot_id)
                        if verb == "state": return service.state_patch(bot_id, body)
                        if verb == "files": return service.import_file(bot_id, body)
                        if verb == "uploads": return service.upload_file(bot_id, body)
                        if verb == "handoffs": return service.delegate(bot_id, body["work_id"], body)
                    if len(parts) == 3 and parts[0] == "tasks":
                        task_id, verb = parts[1:]
                        if verb == "approve": return service.approve(task_id, body)
                        if verb == "cancel": return service.cancel(task_id)
                        if verb == "reconcile": return service.reconcile(task_id)
                        if verb == "resolve": return service.resolve_task(task_id, body)
                        if verb == "retry": return service.retry_task(task_id)
                    if len(parts) == 3 and parts[0] == "routines":
                        routine_id, verb = parts[1:]
                        routine = service.store.get("routine", routine_id)
                        owner = routine["owner_bot_id"]
                        if verb == "metadata": return service.routine_metadata(routine_id, body)
                        if verb == "edit": return service.update_routine(owner, routine_id, body, require_approval=True)
                        if verb == "run": return service.run_routine_now(owner, routine_id)
                        if verb == "pause": return service.pause_routine(owner, routine_id, False)
                        if verb == "resume": return service.pause_routine(owner, routine_id, True)
                        if verb == "approve": return service.approve_routine(owner, routine_id, expected_digest=body.get("digest"),
                                                                             authority=body.get("authority"))
                    if len(parts) == 3 and parts[0] == "bot-proposals" and parts[2] == "approve":
                        return service.approve_bot_proposal(parts[1], expected_digest=body.get("digest"))
                    if len(parts) == 3 and parts[0] == "notifications" and parts[2] == "read":
                        note = service.store.get("notification", parts[1])
                        return service.mark_notification(note["bot_id"], note["id"])
                    if len(parts) == 3 and parts[0] == "installations" and parts[2] == "probe":
                        return service.probe(parts[1])
                    if len(parts) == 3 and parts[0] == "hosts" and parts[2] == "browse":
                        return service.browse(parts[1], body)
                    if len(parts) == 3 and parts[0] == "installations" and parts[2] == "config":
                        return service.commit_installation_config(parts[1], installation_config[0])
                    if len(parts) == 3 and parts[0] == "artifacts" and parts[2] == "copy":
                        return service.transfer(parts[1], body)
                    if len(parts) == 3 and parts[0] == "turns" and parts[2] == "cancel":
                        return self.public_turn(service.cancel_turn(parts[1]))
                    # Existing work routes use the singular "work" segment (see the
                    # GET kind map); keep cancel consistent with that convention.
                    if len(parts) == 3 and parts[0] in ("work", "works") and parts[2] == "cancel":
                        return service.cancel_work(parts[1])
                    if len(parts) == 3 and parts[0] == "turns" and parts[2] == "retry":
                        return self.public_turn(service.retry_turn(parts[1], body))
                    if len(parts) == 3 and parts[0] == "claims" and parts[2] == "resolve":
                        from .runner import command
                        claim = service.store.get("claim", parts[1])
                        evidence = str(body.get("evidence", "")).strip()
                        if set(body) != {"confirmed_stopped", "evidence"} or claim["status"] != "unknown" or body.get("confirmed_stopped") is not True or len(evidence) < 10:
                            raise Fault("operator_evidence_required")
                        audit = service.store.put("operator_action", {"id": uid("op"), "action": "resolve_resource_claim",
                            "claim_id": claim["id"], "resource_key": claim["key"], "status": "requested",
                            "evidence": evidence, "created": time.time()})
                        resource = service.execution.resources[claim["key"]]
                        try:
                            if command(resource["release_argv"]):
                                raise Fault("resource_release_failed")
                        except Exception:
                            audit.update(status="failed", finished=time.time())
                            service.store.put("operator_action", audit)
                            raise
                        audit.update(status="succeeded", finished=time.time())
                        service.store.put("operator_action", audit)
                        claim.update(status="released", operator_evidence=evidence, resolved_at=time.time(), operator_action_id=audit["id"])
                        return service.store.put("claim", claim)
                    raise Fault("not_found", 404)
                # `upgrade` waits on the device's own command result, which a
                # concurrent connector sync must be able to commit. It therefore
                # runs outside Store.once: no transaction and no DB lock is held
                # while broker.request polls.
                external = len(parts) == 3 and (parts[2] in {"probe", "files", "uploads", "browse", "copy", "cancel",
                                                             "reconcile", "resolve", "upgrade", "file-receive",
                                                             "rollback-memory"})
                if len(parts) == 3 and parts[0] == "installations" and parts[2] == "config":
                    committed = service.store.once_lookup("http:" + path, key, body)
                    if committed is not None:
                        self.respond(committed); return
                    installation_config[0] = service.prepare_installation_config(parts[1], body)
                self.respond(action() if external else service.store.once("http:" + path, key, body, action))
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            except Exception as error:
                self.error(error)

        def error(self, error):
            code = error.code if isinstance(error, Fault) else "invalid_request" if isinstance(error, (KeyError, ValueError, TypeError)) else "internal_error"
            status = error.status if isinstance(error, Fault) else 400 if code == "invalid_request" else 500
            path = urlsplit(self.path).path
            if status >= 500:
                log.exception("request failed %s code=%s", path, code)
            else:
                log.info("request rejected %s code=%s status=%s", path, code, status)
            advice = error.advice if isinstance(error, Fault) and error.advice else None
            message = code if not advice else "%s: %s" % (code, advice)
            body = {"code": code, "message": message, "retryable": False}
            if advice:
                body["advice"] = advice
            self.respond(body, status)

    server = Server((host, port), Handler)
    if port == 0:
        origin = f"http://{host}:{server.server_port}"
    server.daemon_threads = True
    return server
