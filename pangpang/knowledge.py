"""External Knowledge MCP connection contract. No content store or index.

The operator registers endpoints and installation bindings. Native executors read
the external service directly; credentials remain in the installation's existing
environment/Vault. A selected connection is not a same-account OS sandbox.
"""
import copy
import re
from urllib.parse import urlsplit

from .store import Fault, uid
from .runner import CODEX_APP_SERVER
from .execution import stdin_protocol_for


def validate_bindings(value):
    """Device/operator-owned endpoint + credential-reference allowlist."""
    if not isinstance(value, list) or len(value) > 16:
        raise Fault("invalid_knowledge_binding", 400)
    result = []
    for row in value:
        if not isinstance(row, dict) or set(row) - {"url", "bearer_token_env"}:
            raise Fault("invalid_knowledge_binding", 400)
        url, env = row.get("url"), row.get("bearer_token_env")
        if not isinstance(url, str) or len(url) > 2000 or any(ord(c) < 32 for c in url):
            raise Fault("invalid_knowledge_endpoint", 400)
        try:
            endpoint = urlsplit(url)
            endpoint.port
        except ValueError:
            raise Fault("invalid_knowledge_endpoint", 400)
        if (not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
                or not (endpoint.scheme == "https" or endpoint.scheme == "http" and endpoint.hostname in {"localhost", "127.0.0.1", "::1"})):
            raise Fault("invalid_knowledge_endpoint", 400)
        if env is not None and (not isinstance(env, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", env)
                                or env.startswith(("PANGPANG_", "XIAN_PANGPANG_"))):
            raise Fault("invalid_knowledge_credential_reference", 400)
        binding = {"url": url, "bearer_token_env": env}
        if binding in result:
            raise Fault("duplicate_knowledge_binding", 400)
        result.append(binding)
    return result


def binding_allowed(installation, connection):
    return {"url": connection.get("url"), "bearer_token_env": connection.get("bearer_token_env")} in installation.get("knowledge_bindings", [])


def approved_installation(service, installation):
    host = service.execution.hosts[installation["host_id"]]
    if host.get("transport") == "connector":
        from .usage import _optional
        probe = _optional(service.store, "probe", installation["id"]) or {}
        return (probe.get("manifest") or {})
    return installation


def normalize(service, body):
    if not isinstance(body, dict) or set(body) - {"title", "url", "installation_ids", "bot_ids", "bearer_token_env", "enabled", "revision"}:
        raise Fault("invalid_knowledge_connection", 400)
    title, url = body.get("title"), body.get("url")
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise Fault("invalid_knowledge_connection", 400)
    if not isinstance(url, str) or len(url) > 2000 or any(ord(c) < 32 for c in url):
        raise Fault("invalid_knowledge_endpoint", 400)
    try:
        endpoint = urlsplit(url)
        endpoint.port
    except ValueError:
        raise Fault("invalid_knowledge_endpoint", 400)
    if (not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
            or not (endpoint.scheme == "https" or endpoint.scheme == "http" and endpoint.hostname in {"localhost", "127.0.0.1", "::1"})):
        raise Fault("invalid_knowledge_endpoint", 400, advice="Use an HTTPS MCP URL without credentials/query/fragment; tokens belong in the installation environment. Localhost HTTP is allowed for local services.")
    ids, bots = body.get("installation_ids"), body.get("bot_ids", [])
    for values in (ids, bots):
        if (not isinstance(values, list) or len(values) > 32
                or any(not isinstance(v, str) or not v for v in values) or len(set(values)) != len(values)):
            raise Fault("invalid_knowledge_binding", 400)
    if not ids:
        raise Fault("knowledge_installation_required", 400)
    for key in ids:
        inst = service.execution.installations.get(key)
        if not inst or stdin_protocol_for(inst.get("adapter")) != CODEX_APP_SERVER:
            raise Fault("knowledge_executor_unsupported", 400,
                        advice="This interface currently supports Codex app-server HTTP MCP installations.")
    for bot_id in bots:
        service.active_bot(bot_id)
    env = body.get("bearer_token_env")
    if env is not None and (not isinstance(env, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", env)
                            or env.startswith(("PANGPANG_", "XIAN_PANGPANG_"))):
        raise Fault("invalid_knowledge_credential_reference", 400)
    enabled = body.get("enabled", True)
    if type(enabled) is not bool:
        raise Fault("invalid_knowledge_connection", 400)
    binding = {"url": url, "bearer_token_env": env}
    for key in ids:
        if not binding_allowed(approved_installation(service, service.execution.installations[key]), binding):
            raise Fault("knowledge_binding_not_approved", 403,
                        advice="Approve this endpoint and credential reference on each executor installation, then probe it before registering the connection.")
    return {"title": title.strip(), "url": url, "installation_ids": ids,
            "bot_ids": bots, "bearer_token_env": env, "enabled": enabled,
            "protocol": "mcp-streamable-http", "native_adapter": "codex-app-server"}


def save(service, body, connection_id=None):
    values = normalize(service, body)
    with service.store.atomic():
        if connection_id:
            previous = service.store.get("knowledge_connection", connection_id)
            if body.get("revision") != previous["revision"]:
                raise Fault("revision_conflict", 409)
        return service.store.put("knowledge_connection", dict(values, id=connection_id or uid("knowledge")))


def selected(service, settings, bot_id, installation_id):
    rows = []
    for key in settings.get("knowledge_connection_ids", []):
        row = service.store.get("knowledge_connection", key)
        frozen = next((binding for binding in settings.get("knowledge_bindings", []) if binding["id"] == key), None)
        if frozen and frozen["revision"] != row["revision"]:
            raise Fault("knowledge_connection_changed", 409)
        if (not row.get("enabled") or installation_id not in row["installation_ids"]
                or row.get("bot_ids") and bot_id not in row["bot_ids"]):
            raise Fault("knowledge_connection_not_authorized", 403,
                        advice="Select an enabled connection bound to this Bot and installation.")
        inst = service.execution.installations.get(installation_id) or {}
        if not inst or not binding_allowed(approved_installation(service, inst), row):
            raise Fault("knowledge_binding_not_approved", 403)
        rows.append(copy.deepcopy({k: row[k] for k in ("id", "revision", "url", "bearer_token_env")}))
    return rows


def task_denied(service, task):
    for binding in task.get("knowledge_connections", []):
        try:
            current = selected(service, {"knowledge_connection_ids": [binding["id"]]},
                               task["owner_bot_id"], task["installation_id"])[0]
        except Fault:
            return "knowledge_connection_not_authorized"
        if current != binding:
            return "knowledge_connection_changed"
    return None


LEAN_INSTRUCTION = (
    "Lean is an OPTIONAL capability selected for this project. Use it only for a relevant formal task. "
    "If unavailable, report that fact; do not claim proof. For formal artifacts include the actual "
    "toolchain/lockfile, source, assumptions/allowed axioms, exact check command and check output. "
    "Do not present sorry/admit, skipped checks or an abstract model as verified implementation. "
    "Ordinary tasks do not need a proof stage.")
