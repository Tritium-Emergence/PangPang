"""Standalone, per-task supervisor. Also uploaded unchanged to SSH hosts.

No daemon installation. The supervisor survives a dropped coordinator connection.
Only a completed receipt with matching execution identity releases capacity.
"""
import argparse
import base64
import errno
import hashlib
import json
import os
import platform
import re
try:
    import fcntl
except ImportError: # Windows has no fcntl; the lock is best-effort there.
    fcntl = None
import secrets
import shutil
import signal
import stat as statmod
import subprocess
import sys
import threading
import tempfile
import time
import uuid
from pathlib import Path


RECEIPT_MAX_BYTES = 1024 * 1024

# L0 process-group cooperative tier. Selected ONLY when the
# spec carries allow_pgroup_cooperative (the host operator's current risk consent,
# see pangpang/consent.py) and no stronger backend exists on this host.
PGROUP_COOPERATIVE = "posix-pgroup-cooperative"

# How long a cancel waits after SIGINT before it hardens. One constant, not a
# config knob: there is no existing kill-timeout setting to reuse. A second
# cancel does not move this clock. The short wait after SIGTERM is the same
# bound the loop already used before SIGKILL.
CANCEL_GRACE_S = 10
CANCEL_TERM_WAIT_S = 3

# Supervision tiers that can confirm their own scope is empty, with the only
# termination evidence each can carry, and their coverage order. Shared by the
# runner (pre-launch refusal), the cloud (commit) and the connector (report /
# resolve) so all three judge a receipt identically.
TREE_EVIDENCE = {"windows-job-object": None,
                 "linux-cgroup-cooperative": "cgroup-v2-populated-zero",
                 PGROUP_COOPERATIVE: "pgroup-empty"}
SUPERVISION_RANK = {PGROUP_COOPERATIVE: 1, "linux-cgroup-cooperative": 2, "windows-job-object": 3}
KNOWN_SUPERVISION = set(TREE_EVIDENCE) | {"posix-process-group", "macos-pgroup-postverify"}


# Controlled paths that end an attempt WITHOUT ever spawning the CLI, each bound to
# the only outcome it may report. Written explicitly by those paths; a missing
# field is never read as "not launched".
NOT_LAUNCHED_OUTCOME = {"runner_prelaunch": "failed", # runner refused/failed before spawn
                        "device_rejected": "failed", # connector gate refused the start
                        "never_started": "cancelled", # no run directory ever existed
                        "queued_cancel": "cancelled"} # cancelled before any launch


def receipt_proof_ok(receipt, floor=None):
    """Is this receipt a terminal proof that may settle its attempt? Pure: depends
    only on the receipt and the attempt's supervision floor frozen at submit —
    never on the CURRENT deployment level or consent, which govern new launches
    only. Always: process_tree_confirmed is True, the label (if any) is known and
    any evidence is exactly what that label produces. Then, for an attempt with a
    frozen floor:
      - operator_resolution (operator evidence recorded cloud-side) may only cancel;
      - not_launched must name a controlled pre-launch path and its one outcome;
      - anything else is treated as having run the CLI, whatever its status, and
        needs a tree-capable label with its evidence, at least the floor.
    A legacy floor-less attempt (submitted before the floor existed, possibly by a device
    that never writes not_launched) keeps the previous rule: a non-success
    without exit_code is taken as not launched.
    Not attestation: L0 trusts the same-account device; this rejects incomplete or
    contradictory reports (version skew, bugs)."""
    if receipt.get("process_tree_confirmed") is not True:
        return False
    label, evidence = receipt.get("supervision"), receipt.get("termination_evidence")
    status = receipt.get("status")
    if label is not None and label not in KNOWN_SUPERVISION:
        return False
    if evidence is not None and (label not in TREE_EVIDENCE or evidence != TREE_EVIDENCE[label]):
        return False
    if floor is None:
        if status != "succeeded" and "exit_code" not in receipt:
            return True
    elif receipt.get("operator_resolution"):
        return status == "cancelled"
    elif "not_launched" in receipt:
        return (NOT_LAUNCHED_OUTCOME.get(receipt["not_launched"]) == status
                and evidence is None and "exit_code" not in receipt)
    elif floor not in SUPERVISION_RANK:
        return False # an unknown floor is never "no floor"
    if label not in TREE_EVIDENCE or evidence != TREE_EVIDENCE[label]:
        return False
    return SUPERVISION_RANK[label] >= SUPERVISION_RANK.get(floor, 0)


def check_control_separation(roots, control_roots):
    """Reject overlapping real paths, including ancestor roots and junctions.

    This is a path-policy check, not OS confinement of the CLI process.
    """
    for root in roots:
        workspace = Path(root).resolve()
        for control in control_roots:
            protected = Path(control).resolve()
            if workspace == protected or workspace in protected.parents or protected in workspace.parents:
                raise ValueError("workspace_overlaps_control_plane")


INBOX_DIR = ".pangpang-inbox"
LIST_MAX_ENTRIES = 500


def _inbox_name(raw):
    """A safe single path component for an uploaded file's name."""
    name = Path(str(raw or "").replace("\\", "/")).name.strip()
    name = re.sub(r"[\x00-\x1f<>:\"|?*]", "_", name).lstrip(".")[:120]
    return name or "upload"


def receive_file(spec):
    """Store bytes sent from the chat (paste / drag / pick) on THIS host, inside its
    first allowed root: <root>/.pangpang-inbox/<YYYYMMDD>/<random>-<name>. The device
    picks the place (the cloud does not know a connector's roots); exclusive create,
    bounded like any transfer, and the target is re-checked inside the roots."""
    roots = spec["allowed_roots"]
    if not roots:
        raise ValueError("no_allowed_roots")
    data = base64.b64decode(spec["data"], validate=True)
    if len(data) > HARVEST_MAX_FILE_BYTES:
        raise ValueError("transfer_limit_8MiB")
    folder = Path(roots[0]).expanduser().resolve() / INBOX_DIR / time.strftime("%Y%m%d")
    target = checked(str(folder / (secrets.token_hex(4) + "-" + _inbox_name(spec["path"]))), roots, False)
    target.parent.mkdir(parents=True, exist_ok=True)
    target = checked(str(target), roots, False) # the folder chain may not have existed before
    with open(target, "xb") as out:
        out.write(data)
    return {"path": str(target), "digest": hashlib.sha256(data).hexdigest(), "size": len(data)}


def list_dir(spec):
    """Directory listing for the file picker, confined to the allowed roots. An empty
    path lists the roots themselves. Bounded; entries that cannot be stat'ed are
    skipped; symlinks are reported as such and never followed out of the roots."""
    roots = spec["allowed_roots"]
    if not spec.get("path"):
        return {"path": None, "parent": None, "truncated": False,
                "entries": [{"name": str(Path(r).expanduser().resolve()), "type": "dir"} for r in roots]}
    p = checked(spec["path"], roots)
    if not p.is_dir():
        raise ValueError("not_a_directory")
    entries, truncated = [], False
    with os.scandir(p) as it:
        for entry in it:
            if len(entries) >= LIST_MAX_ENTRIES:
                truncated = True
                break
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            kind = ("link" if statmod.S_ISLNK(st.st_mode) else "dir" if statmod.S_ISDIR(st.st_mode)
                    else "file" if statmod.S_ISREG(st.st_mode) else None)
            if kind:
                entries.append({"name": entry.name, "type": kind, "size": st.st_size if kind == "file" else None,
                                "mtime": int(st.st_mtime)})
    entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
    in_root = any(p == Path(r).expanduser().resolve() for r in roots)
    return {"path": str(p), "parent": None if in_root else str(p.parent), "truncated": truncated, "entries": entries}


def read_file_bytes(path):
    """Read and hash the same bounded regular-file descriptor."""
    fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_BINARY", 0)
                 | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as source:
        if not statmod.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("regular_file_required")
        raw = source.read(HARVEST_MAX_FILE_BYTES + 1)
    if len(raw) > HARVEST_MAX_FILE_BYTES:
        raise ValueError("transfer_limit_8MiB")
    return {"data": base64.b64encode(raw).decode(), "digest": hashlib.sha256(raw).hexdigest(), "size": len(raw)}


def archive_artifacts(directory, artifacts, roots, execution_id):
    """Supervisor-owned versions; later workspace edits cannot change a delivery."""
    archive = directory / "artifacts"
    archive.mkdir(exist_ok=True)
    for item in artifacts:
        try:
            content = read_file_bytes(checked(item["path"], roots))
            if content["digest"] != item["digest"]:
                raise ValueError("source_changed")
            target = archive / item["digest"]
            try:
                with target.open("xb") as out:
                    out.write(base64.b64decode(content["data"]))
                    out.flush()
                    os.fsync(out.fileno())
            except FileExistsError:
                if file_hash(target) != item["digest"]:
                    raise ValueError("snapshot_digest_mismatch")
            item["snapshot_execution_id"] = execution_id
        except (OSError, ValueError) as error:
            item["snapshot_error"] = type(error).__name__

# Auto-harvest limits. A run may produce artifacts the model never declared
# (e.g. matplotlib writes chart.png). We collect them from a dedicated output
# dir (primary) + a shallow cwd scan for new media/docs (fallback), bounded so
# a runaway executor cannot fill the DB or stall the harvest.
HARVEST_MAX_FILES = 64
# Keep in lockstep with the download `read` transfer cap (8 MiB, see the
# `read` action below): a larger cap would let us register an artifact that
# can never be downloaded ("transfer_limit_8MiB"). Raising both to stream big
# media is deferred to future media-preview work.
HARVEST_MAX_FILE_BYTES = 8 * 1024 * 1024
HARVEST_MAX_TOTAL_BYTES = 256 * 1024 * 1024
# Bound the harvest itself (not just what we accept): a dir stuffed with
# millions of duplicate/filtered files must not stall a task's terminal receipt.
HARVEST_MAX_SCAN = 20000 # entries looked at across a single harvest_dir call
HARVEST_MAX_SECONDS = 30 # wall-clock ceiling per harvest_dir call
# cwd-fallback only picks up *new* files with these deliverable extensions, so a
# task run inside a real project dir does not vacuum up source/temp/build files.
HARVEST_FALLBACK_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".tiff",
    ".mp4", ".webm", ".mov", ".mkv", ".avi",
    ".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac",
    ".pdf", ".docx", ".xlsx", ".pptx", ".csv", ".md", ".html", ".htm",
}
# Output-dir harvest has no deliverable-extension filter: any file the executor
# wrote can be the product. It still skips toolchain trees created for isolation
# (pip/venv). A `.venv-offline` would otherwise fill HARVEST_MAX_FILES with
# packaging metadata and crowd out real deliverables. Names are matched
# case-insensitively. `.venv*` is a prefix, so `.venv` and `.venv-offline` both
# match. LICENSE/RECORD/WHEEL/METADATA are skipped only because they live in
# these trees, not because those filenames are banned at the harvest root.
_HARVEST_NOISE_DIR_NAMES = frozenset({"venv", "site-packages", "__pycache__"})


def _harvest_noise_dir(name):
    low = name.lower()
    return (low.startswith(".venv")
            or low in _HARVEST_NOISE_DIR_NAMES
            or low.endswith(".dist-info")
            or low.endswith(".egg-info"))


def _harvest_noise_file(name):
    low = name.lower()
    return low.endswith(".pyc") or low == "pyvenv.cfg" or low.startswith("activate")


def _harvest_one(path, roots, *, oversize=None):
    """Securely hash+size a candidate file. Returns an artifact dict or None.

    Refuses anything that is not a plain regular file (symlink / junction /
    FIFO / device / socket) and re-validates the path stays inside allowed
    roots. Opens the file once (non-blocking, no-follow) and stats the
    *descriptor* (not the path) so a swap between check and read cannot
    redirect us (TOCTOU) or block us on a FIFO."""
    try:
        p = checked(str(path), roots) # resolves, rejects out-of-root + reparse
    except (ValueError, OSError, RuntimeError):
        return None
    try:
        # O_NONBLOCK: a file swapped to a FIFO after the is_file() check would
        # otherwise block os.open(O_RDONLY) forever (no writer) and stall the
        # whole harvest with no timeout. O_NOFOLLOW: refuse a symlinked final
        # component. Then verify the *opened descriptor* is a regular file.
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        fd = os.open(str(p), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not statmod.S_ISREG(st.st_mode):
            return None
        if st.st_size > HARVEST_MAX_FILE_BYTES:
            if oversize:
                oversize(p, st.st_size)
            return None
        h = hashlib.sha256()
        read = 0
        # Cap the ACTUAL bytes read, not the pre-read stat: a file that grows
        # after fstat() cannot make us read past the per-file limit.
        while read < HARVEST_MAX_FILE_BYTES:
            block = os.read(fd, min(1024 * 1024, HARVEST_MAX_FILE_BYTES - read))
            if not block:
                break
            h.update(block)
            read += len(block)
        # The file may grow while hashing. Never publish the digest of just
        # its first 8 MiB. Read no extra content and inspect the same descriptor.
        final_size = os.fstat(fd).st_size
        if final_size != read:
            if oversize and final_size > HARVEST_MAX_FILE_BYTES:
                oversize(p, final_size)
            return None
        return {"path": str(p), "digest": h.hexdigest(), "size": read}
    finally:
        os.close(fd)


def contract_rel(value, *, windows=None):
    """Lexical contract path shared by the runner and the chat filter.

    `.` and empty `/` segments drop out, so `sub/./a.md` and `sub//a.md` name
    `sub/a.md` — the path pathlib opens. `..` and an absolute path are not names.
    On POSIX a backslash and a space are filename characters and stay put.
    On Windows `\\` is a separator, same as `/`.
    """
    if not isinstance(value, str) or value == "":
        return None
    if windows is None:
        windows = os.name == "nt"
    text = value.replace("\\", "/") if windows else value
    if text.startswith("/") or (windows and len(text) >= 2 and text[1] == ":"):
        return None
    parts = []
    for part in text.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def _inside(path, root):
    """True when resolved `path` is inside resolved `root`."""
    if not root:
        return False
    try:
        Path(path).resolve(strict=False).relative_to(
            Path(root).expanduser().resolve(strict=False))
    except (ValueError, OSError):
        return False
    return True


def _rel_under(path, root):
    """Contract identity of `path` inside `root`, or None when it is not inside.

    This is the only identity the chat filter re-derives from the absolute path.
    A declaration string is not a substitute: a symlink alias must not take the
    digest slot under the contract name while the bytes live somewhere else.
    """
    if not root:
        return None
    try:
        rel = Path(path).resolve(strict=False).relative_to(
            Path(root).expanduser().resolve(strict=False))
    except (ValueError, OSError):
        return None
    # as_posix uses the platform separator only. On POSIX a backslash in a
    # filename stays a backslash; contract_rel must not turn it into a slash.
    return contract_rel(rel.as_posix())


def _in_contract(rel, contract):
    """Host path case: Windows folds, every other host is exact."""
    if not rel or not contract:
        return False
    if rel in contract:
        return True
    if os.name != "nt":
        return False
    folded = rel.casefold()
    return any(name.casefold() == folded for name in contract)


def _path_rel(art, output_dir, cwd):
    """Where the bytes sit, relative to the output dir or cwd. Not a declaration."""
    if not isinstance(art, dict):
        return None
    return _rel_under(art.get("path"), output_dir) or _rel_under(art.get("path"), cwd)


def _note_harvested(artifacts, seen, budget, art, *, source, rel, contract=None,
                    output_dir=None, cwd=None):
    """Record one file. One digest, one slot.

    `rel` is the chat name (the contract name when this lookup found the file
    inside the boundary). The path is where the bytes sit. A later file whose
    path is itself a contract name replaces an alias that only borrowed one.
    """
    chat = contract_rel(rel) if isinstance(rel, str) else None
    located = _path_rel(art, output_dir, cwd)
    if chat is None:
        chat = located
    item = dict(art, source=source)
    if chat:
        item["rel"] = chat
    digest = art["digest"]
    if digest in seen:
        for index, old in enumerate(artifacts):
            if old.get("digest") != digest:
                continue
            # Only a path inside the output dir counts as the contract file.
            # A cwd file whose relative name matches must not replace an
            # output_dir or declared binding that already holds this digest.
            if source == "cwd_fallback" and old.get("source") in {"output_dir", "declared"}:
                break
            old_located = _rel_under(old.get("path"), output_dir) if output_dir else None
            new_located = _rel_under(art.get("path"), output_dir) if output_dir else None
            if _in_contract(new_located, contract) and not _in_contract(old_located, contract):
                artifacts[index] = item
            elif (_in_contract(chat, contract)
                  and not _in_contract(old.get("rel"), contract)
                  and not _in_contract(old_located, contract)):
                artifacts[index] = item
            break
        return
    if budget["files"] <= 0 or art["size"] > budget["bytes"]:
        return
    seen.add(digest)
    budget["files"] -= 1
    budget["bytes"] -= art["size"]
    artifacts.append(item)


def harvest_dir(root, roots, *, recursive, source, budget, seen_digests,
                new_only_names=None, exts=None, contract=None, into=None,
                output_dir=None, cwd=None, oversize=None):
    """Collect artifacts under `root`, bounded by a shared `budget`.

    budget: mutable {"files": n, "bytes": n} decremented as we accept files.
    seen_digests: set of content hashes already collected (cross-source dedupe).
    new_only_names: if given, only names NOT in this set qualify (cwd fallback).
    exts: if given, only these lowercased suffixes qualify (cwd fallback).

    Toolchain directories (`.venv*`, `venv`, `site-packages`, `__pycache__`,
    `*.dist-info`, `*.egg-info`) are not walked, and `*.pyc` / `pyvenv.cfg` /
    `Activate*` files are skipped. Neither spends `budget`."""
    out = into if into is not None else []
    # Cap the number of entries we even LOOK at (independent of how many we
    # accept), and cap wall-clock, so a directory stuffed with millions of
    # tiny/duplicate files cannot stall the harvest (files that dedupe or fail
    # a filter do not consume `budget`, so scanning must be bounded separately).
    scanned = 0
    deadline = time.time() + HARVEST_MAX_SECONDS
    try:
        base = Path(root)
        if not base.is_dir() or base.is_symlink():
            return out
        # Enumerate candidate files WITHOUT following directory symlinks — a
        # symlinked subdir could otherwise walk us out of the run dir / into a
        # huge external tree (checked() would reject the leaf, but the traversal
        # itself must not escape). os.walk(followlinks=False) is the guarantee.
        if recursive:
            def gen():
                # topdown so a pruned toolchain directory is never listed. Its
                # files therefore cannot spend the scan cap or the file budget
                # ahead of real deliverables in a later sibling directory.
                for dirpath, dirnames, filenames in os.walk(base, topdown=True, followlinks=False):
                    dirnames[:] = [name for name in dirnames if not _harvest_noise_dir(name)]
                    for name in filenames:
                        yield Path(dirpath) / name
            it = gen()
        else:
            it = iter(base.iterdir())
        for entry in it:
            if budget["files"] <= 0 or budget["bytes"] <= 0:
                break
            scanned += 1
            if scanned > HARVEST_MAX_SCAN or time.time() > deadline:
                break
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
            except OSError:
                continue
            if new_only_names is not None and entry.name in new_only_names:
                continue
            if _harvest_noise_file(entry.name):
                continue
            if exts is not None and entry.suffix.lower() not in exts:
                continue
            art = _harvest_one(entry, roots, oversize=oversize)
            if not art:
                continue
            rel = _rel_under(art["path"], base)
            if art["digest"] in seen_digests:
                # A contract path takes the slot a same-bytes sibling already holds.
                _note_harvested(out, seen_digests, budget, art, source=source, rel=rel,
                                contract=contract, output_dir=output_dir, cwd=cwd)
                continue
            if art["size"] > budget["bytes"]:
                continue
            _note_harvested(out, seen_digests, budget, art, source=source, rel=rel,
                            contract=contract, output_dir=output_dir, cwd=cwd)
    except OSError:
        pass
    return out


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


def checked(raw, roots, must_exist=True):
    p = Path(raw).expanduser().resolve(strict=must_exist)
    if not any(p.is_relative_to(Path(r).expanduser().resolve()) for r in roots):
        raise ValueError("path_outside_allowed_roots")
    if os.name == "nt":
        # Refuse reparse components even when their resolved target is in-root.
        q = Path(raw).absolute()
        for part in [q, *q.parents]:
            if part.exists() and getattr(part.lstat(), "st_file_attributes", 0) & 0x400:
                raise ValueError("reparse_path_not_supported")
    return p


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


# Token boundary, so a neighbouring name ($XPP_OUTPUT_DIR_BACKUP) is NOT a mention
# of this one — the same rule a shell applies.
OUTPUT_DIR_VAR = re.compile(r"\$XPP_OUTPUT_DIR(?![A-Za-z0-9_])")


def execution_output_dir(cwd, execution_id):
    """Deliverable directory supervise() creates: <cwd>/.xpp-out/<execution_id>.

    Pure join of the task cwd and execution id. No filesystem access, so the
    control plane can name the same directory from values it already stored.
    """
    return Path(cwd) / ".xpp-out" / str(execution_id)


def bind_output_dir(prompt, output_dir):
    """: name the output boundary LITERALLY in the executor prompt.

    The control plane writes the delivery obligation (and the HARD
    required_outputs contract) relative to $XPP_OUTPUT_DIR, because only the runner
    knows the real directory — it is created per execution, after the prompt is
    built. But an executor restricted to file tools has NO shell to expand a
    variable, so it would write to cwd and miss the contract. Substituting here, at
    the one place that knows the path, closes that gap for every executor shape.

    Deterministic and system-generated (SIS): the directory comes from the runner,
    never from model text. With no output_dir (read-only cwd degrades to none) the
    prompt is left alone — there is no truthful path to put there, and the env var
    is equally absent."""
    # A lambda replacement, never a template: a Windows path is full of backslashes
    # and re.sub would read them as escapes.
    return prompt if not output_dir else OUTPUT_DIR_VAR.sub(lambda _: str(output_dir), prompt)


# Claude Code online inject. The string is the stdin_protocol
# value. Session id is UUID(execution_id hex); it is not stored.
CLAUDE_STREAM_JSON = "claude-stream-json"
# Codex app-server JSON-RPC on the same stdin the supervisor already owns.
# Not claude-stream-json. `codex exec` (closed stdin) is not this protocol.
CODEX_APP_SERVER = "codex-app-server"
# Tier 2. Not an open stdin. First launch passes `--session-id`; a mailbox
# interrupt SIGINTs the turn, then the next launch is `--resume` of that same
# derived id. The mark file is the run directory's sibling of `cancel`: the
# cgroup child reads it, and it is not a second store.
CLI_SESSION_RESUME = "cli-session-resume"
# ACP on the same stdin the supervisor already owns. Not an interjection
# tier and not a resume. The string is the spec's session_protocol.
ACP = "acp"
ACP_PROTOCOL_VERSION = 1
_SESSION_PROTOCOLS = frozenset({ACP})
# Best-effort denylist of silent-accept flags. It only sees the forms
# written below (`--flag` and `--flag=value`). It is not a security
# boundary: a split `--flag value`, an unknown alias, or a later argv
# edit can slip past it. The real guarantee is that the runner never
# answers a permission request on the user's behalf: without a bridge it
# leaves the request pending (`acp_leave_pending`); with the chat
# bridge declared it writes back only the user's explicit chat decision.
_ACP_SILENT_ACCEPT = frozenset({
    "--yolo",
    "--approve-for-me",
    "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-skip-permissions",
    "--permission-mode=bypassPermissions",
    "--permission-mode=dontAsk",
})
SESSION_RESUME_MARK = "session-resume"
STEER_FILE = "injects.jsonl"
STEER_MAX_BYTES = 1024 * 1024
# Chat confirmation for a catalog-declared permission bridge. One
# small file beside the run directory. Undeclared adapters never touch it.
PERMISSION_BRIDGE_CHAT = "chat"
PERMISSION_FILE = "permissions.jsonl"
PERMISSION_MAX_BYTES = 256 * 1024
# How long an unanswered prompt stays open before a denial is written.
# Shorter only when the spec names permission_timeout_s inside this cap.
# There is no path that turns the wait into an allow.
PERMISSION_WAIT_S = 120.0
# After a result event, keep stdin open this long so a mailbox row already
# waiting is written, then close so a CLI that reads until EOF can exit.
STREAM_IDLE_CLOSE_S = 0.25


def session_id_from_execution(execution_id):
    """`--session-id` for an attempt. `exec-` + uuid4().hex, nothing else."""
    if not isinstance(execution_id, str) or not re.fullmatch(r"exec-[0-9a-f]{32}", execution_id):
        raise ValueError("invalid_execution_id")
    return str(uuid.UUID(hex=execution_id[5:]))


def acp_argv(argv):
    """ACP launch argv. The prompt stays off the process list.

    This does not append a protocol subcommand or an approval flag.
    `_ACP_SILENT_ACCEPT` is best-effort, not a security boundary: it
    rejects the listed `--flag` and `--flag=value` forms only. The real
    guarantee is that the runner never answers a permission request on the
    user's behalf (`acp_leave_pending`; the chat bridge, when declared,
    writes back only the user's explicit decision).
    """
    cleaned = []
    for part in argv:
        if not isinstance(part, str):
            cleaned.append(part)
            continue
        if "{prompt}" in part:
            continue
        name = part.split("=", 1)[0]
        if part in _ACP_SILENT_ACCEPT or name in _ACP_SILENT_ACCEPT:
            raise ValueError("acp_silent_accept_forbidden")
        cleaned.append(part)
    return cleaned


def executor_argv(spec, prompt, *, resume=False):
    """CLI argv. Stream-json keeps the prompt off the process list and appends
    `--flag=value` protocol flags, plus `--verbose` (Claude Code refuses
    `--print` + stream-json without it). `-p` is appended only when argv does
    not already carry `-p` or `--print`: without print mode the CLI ignores
    `--output-format` and writes the startup banner instead of tool NDJSON.
    Flags are appended after the stored argv, so a `--settings <value>` pair
    already there keeps its value and is not replaced by a protocol flag.
    A wrapper that runs `claude --settings <file> "$@"` therefore forwards
    those flags to the inner claude. Permission flags already in argv stay.
    `--fork-session` is refused: the session id is this attempt's own.

    Codex app-server rewrites a stored `exec` invocation into `app-server` on
    stdio. Sandbox and approval values are not renamed here; the session sends
    them on `thread/start`. An argv that is not the Codex CLI is left alone so
    a non-Codex command keeps the closed-stdin path. Closed-stdin `codex exec`
    (no app-server protocol) gains one `--json` so stdout is JSONL. The
    app-server launch does not: that flag is exec-only, and the session
    already writes `item/started` events.

    Tier 2 session-resume appends `--session-id` or, once `resume` is set,
    `--resume` of that same derived id. It never passes both, and it never
    adds an approval flag.

    An OpenCode-family command (``opencode`` or ``*-opencode``, optional
    ``.exe`` / ``.cmd`` / ``.bat``) with no subcommand gains one trailing
    ``run``. The default command is the interactive TUI, which waits at an
    input prompt until this runner kills it. ``run`` with no message
    arguments reads a closed non-TTY stdin as the message, which is the
    prompt this runner already writes and closes. The prompt is not copied
    onto argv: message arguments are joined with that stdin, so both would
    deliver it twice. A stored ``run``, any other bare word, or an option
    whose arity is not known is left unchanged. ``--auto`` is not added: it
    approves permission prompts.

    ACP is a session_protocol. It does not append flags. An unregistered
    session_protocol is refused rather than falling through to closed stdin.
    """
    raw = [part for part in (spec.get("argv") or [])]
    if spec.get("deadline_at") is not None and time.time() >= spec["deadline_at"]:
        raise ValueError("project_deadline_exceeded")
    if spec.get("knowledge_connections"):
        if spec.get("stdin_protocol") != CODEX_APP_SERVER:
            raise ValueError("knowledge_executor_unsupported")
        for connection in spec["knowledge_connections"]:
            name = "pp_" + hashlib.sha256(connection["id"].encode()).hexdigest()[:20]
            prefix = "mcp_servers." + name + "."
            raw += ["-c", prefix + "url=" + json.dumps(connection["url"], ensure_ascii=False),
                    "-c", prefix + "required=true", "-c", prefix + "enabled=true",
                    "-c", prefix + "startup_timeout_sec=15"]
            if connection.get("bearer_token_env"):
                raw += ["-c", prefix + "bearer_token_env_var=" + json.dumps(connection["bearer_token_env"])]
    session_protocol = spec.get("session_protocol")
    if session_protocol is not None:
        if spec.get("stdin_protocol") or spec.get("resume_protocol"):
            raise ValueError("session_protocol_conflict")
        if session_protocol == ACP:
            return acp_argv(raw)
        raise ValueError("session_protocol_unsupported:" + str(session_protocol))
    protocol = spec.get("stdin_protocol")
    if protocol == CLAUDE_STREAM_JSON:
        argv = [part for part in raw if "{prompt}" not in part]
        session = session_id_from_execution(spec["execution_id"])
        # Claude Code 2.1.x exits immediately when --print is combined with
        # --output-format=stream-json unless --verbose is also present.
        # Append, never insert: a stored `--settings <file>` must keep that
        # file as its value, and the protocol flags must stay behind it so a
        # wrapper's `"$@"` forwards them to the inner claude.
        if not any(part in ("-p", "--print") for part in argv):
            argv.append("-p")
        argv += [
            "--input-format=stream-json",
            "--output-format=stream-json",
            "--verbose",
            "--replay-user-messages",
            "--session-id=" + session,
        ]
        if any(part == "--fork-session" or part.startswith("--fork-session=") for part in argv):
            raise ValueError("fork_session_forbidden")
        return argv
    if protocol == CODEX_APP_SERVER:
        if any(part == "fork" or (isinstance(part, str) and part.startswith("--fork")) for part in raw):
            raise ValueError("fork_session_forbidden")
        plan = codex_app_server_plan(raw)
        if plan is None:
            return [part.replace("{prompt}", prompt) for part in raw]
        return plan[0]
    resume_protocol = spec.get("resume_protocol")
    if resume_protocol == CLI_SESSION_RESUME:
        return cli_session_argv(raw, spec.get("execution_id"), resume=resume)
    if protocol:
        raise ValueError("stdin_protocol_unsupported:" + str(protocol))
    if resume_protocol:
        raise ValueError("resume_protocol_unsupported:" + str(resume_protocol))
    # Scan stored tokens before {prompt} is replaced, so the prompt text is
    # not parsed as a flag or as the `run` subcommand.
    launched, _ = opencode_usage_argv(opencode_run_argv(raw))
    return codex_exec_json_argv([
        part.replace("{prompt}", prompt) if isinstance(part, str) else part
        for part in launched], cli=spec.get("cli"))


def _cli_program_name(token):
    """Basename of a command, with one Windows extension removed."""
    if not isinstance(token, str) or not token or "\x00" in token:
        return ""
    name = os.path.basename(token.replace("\\", "/")).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            return name[:-len(suffix)]
    return name


def _opencode_family_basename(token):
    """True for the OpenCode CLI or a wrapper named for it.

    ``opencode`` and a basename ending in ``-opencode`` match, after one
    ``.exe`` / ``.cmd`` / ``.bat``. A name that only contains those letters
    (``myopencode``, ``opencode-cli``) does not. Same shape as the Claude
    wrapper rule. It is not an allowlist of adapter names.
    """
    name = _cli_program_name(token)
    return name == "opencode" or name.endswith("-opencode")


# Flags `opencode run` (1.19) takes a value for. An unknown option is not
# guessed: inserting `run` as its value would change the command.
_OPENCODE_VALUE_FLAGS = frozenset({
    "-m", "--model", "-s", "--session", "--command", "--agent", "--format",
    "-f", "--file", "--title", "--attach", "-p", "--password", "-u", "--username",
    "--dir", "--port", "--variant", "--log-level", "--replay-limit",
})
_OPENCODE_BOOL_FLAGS = frozenset({
    "--print-logs", "--pure", "-c", "--continue", "--fork", "--thinking",
    "-i", "--interactive", "--mini", "--replay", "--auto", "--yolo",
    "--dangerously-skip-permissions", "--demo", "--share", "-h", "--help",
    "-v", "--version",
})


def opencode_run_argv(argv):
    """Append one ``run`` when this command would otherwise start the TUI.

    Only an OpenCode-family argv[0] is considered. ``run`` is appended after
    the stored tokens so a wrapper's ``opencode -m <model> "$@"`` receives it
    via ``"$@"`` and keeps the model flag in front of the subcommand. The
    prompt stays off this list: ``run`` reads it from the closed stdin this
    runner already writes.

    A bare ``run`` is already the non-interactive command and is not doubled.
    Any other bare word is the operator's subcommand or project path and is
    left alone. ``--`` ends the scan. A known value flag skips its value; a
    ``--flag=value`` token is one flag. An option this table does not know
    leaves the argv unchanged.
    """
    if not argv or not _opencode_family_basename(argv[0]):
        return list(argv)
    index = 1
    while index < len(argv):
        token = argv[index]
        if not isinstance(token, str):
            return list(argv)
        if token == "--" or token == "run":
            return list(argv)
        if not token.startswith("-"):
            return list(argv)
        name, sep, _value = token.partition("=")
        if sep:
            index += 1
            continue
        if name in _OPENCODE_VALUE_FLAGS:
            if index + 1 >= len(argv):
                return list(argv)
            index += 2
            continue
        if name in _OPENCODE_BOOL_FLAGS:
            index += 1
            continue
        return list(argv)
    return [*argv, "run"]


def _codex_cli_basename(token):
    if not isinstance(token, str) or not token:
        return False
    name = os.path.basename(token.replace("\\", "/")).lower()
    for suffix in (".exe", ".cmd", ".bat"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return name == "codex"


def _codex_known_bool(name):
    """Flags that take no value. Unknown options are not guessed to be these."""
    return name in (
        _CODEX_APP_SERVER_BOOL_FLAGS | _CODEX_EXEC_ONLY_BOOL_FLAGS
        | {"--dangerously-bypass-approvals-and-sandbox"}
    )


def codex_exec_json_argv(argv, cli=None):
    """Add one `--json` to a closed-stdin `codex exec` launch.

    Without it, stdout is a human transcript. Activity reads only complete
    JSONL lines (`item.started` / `item.completed`, or app-server
    `item/started`). The app-server rewrite never calls this. A command that
    is not the Codex CLI is unchanged. `--json` is inserted once, immediately
    after `exec`, so it stays a flag rather than a positional after `-`.

    Only a leading `exec` subcommand is rewritten. `--` ends options, so a
    later `exec` is not the subcommand. A known value flag skips its value.
    A known boolean flag is skipped alone. If a leading option's arity is
    not known, the argv is left unchanged: the value of that option must not
    be mistaken for `exec`.
    """
    # The launched basename is the wrapper. `cli` is the command that wrapper
    # finally invokes, declared on the adapter row. Do not infer it from the
    # wrapper name.
    if not argv or (cli != "codex" and not _codex_cli_basename(argv[0])):
        return list(argv)
    if any(part == "--json" or (isinstance(part, str) and part.startswith("--json="))
           for part in argv):
        return list(argv)
    index = 1
    while index < len(argv):
        token = argv[index]
        if not isinstance(token, str):
            return list(argv)
        if token == "--":
            return list(argv)
        if token == "exec":
            return [*argv[:index + 1], "--json", *argv[index + 1:]]
        if token in {"app-server", "-"} or not token.startswith("-"):
            return list(argv)
        name, inline = _codex_flag_name(token)
        if name in _CODEX_VALUE_FLAGS:
            if inline is not None:
                index += 1
                continue
            if index + 1 >= len(argv):
                return list(argv)
            index += 2
            continue
        if _codex_known_bool(name):
            index += 1
            continue
        return list(argv)
    return list(argv)


_SESSION_FLAG_NAMES = {"--session-id", "--resume", "-r"}


def cli_session_argv(argv, execution_id, *, resume):
    """One identity. First process: `--session-id=<derived>`. Continuation:
    `--resume=<same id>` and not `--session-id` (the CLI rejects both).

    The prompt stays off the process list. `--fork-session` is a second
    identity and is refused. Approval flags are not added."""
    session = session_id_from_execution(execution_id)
    cleaned = []
    skip_value = False
    for part in argv:
        if skip_value:
            skip_value = False
            continue
        if not isinstance(part, str):
            cleaned.append(part)
            continue
        if part == "--fork-session" or part.startswith("--fork-session="):
            raise ValueError("fork_session_forbidden")
        if "{prompt}" in part:
            continue
        name, sep, _value = part.partition("=")
        if name in _SESSION_FLAG_NAMES:
            if not sep:
                skip_value = True
            continue
        cleaned.append(part)
    if resume:
        cleaned.append("--resume=" + session)
    else:
        cleaned.append("--session-id=" + session)
    return cleaned


# `codex app-server --help` (0.160.0) accepts these. `--sandbox` is not among
# them: placed after the subcommand it is an error, and placed before it the
# thread still comes up read-only / on-request. The stored token's value is
# sent as `thread/start.sandbox` / `approvalPolicy`, which use the same strings.
_CODEX_APP_SERVER_VALUE_FLAGS = {"-c", "--config", "--enable", "--disable", "--listen"}
_CODEX_APP_SERVER_BOOL_FLAGS = {"--strict-config", "--stdio", "--analytics-default-enabled"}
_CODEX_SANDBOX_FLAGS = {"-s", "--sandbox"}
_CODEX_APPROVAL_FLAGS = {"-a", "--ask-for-approval"}
_CODEX_MODEL_FLAGS = {"-m", "--model"}
_CODEX_CD_FLAGS = {"-C", "--cd"}
_CODEX_EXEC_ONLY_VALUE_FLAGS = {
    "--color", "--output-schema", "--thread-source", "--local-provider",
    "-p", "--profile", "-i", "--image", "--add-dir", "-o", "--output-last-message",
}
_CODEX_EXEC_ONLY_BOOL_FLAGS = {
    "--json", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
    "--ignore-rules", "--oss", "--worktree", "--search", "--no-alt-screen",
    "--no-daemon", "--dangerously-bypass-hook-trust",
    # Automatic review. Not forwarded: this channel never approves a prompt.
    "--approve-for-me",
}
_CODEX_VALUE_FLAGS = (
    _CODEX_APP_SERVER_VALUE_FLAGS | _CODEX_SANDBOX_FLAGS | _CODEX_APPROVAL_FLAGS
    | _CODEX_MODEL_FLAGS | _CODEX_CD_FLAGS | _CODEX_EXEC_ONLY_VALUE_FLAGS
)


def _codex_flag_name(token):
    if isinstance(token, str) and token.startswith("--"):
        name, sep, value = token.partition("=")
        return name, (value if sep else None)
    return token, None


def _codex_take(tokens, index):
    """One flag and its value, plus the index just past them."""
    token = tokens[index]
    name, inline = _codex_flag_name(token)
    if inline is not None or name not in _CODEX_VALUE_FLAGS:
        return name, inline, [token], index + 1
    if index + 1 < len(tokens):
        return name, tokens[index + 1], [token, tokens[index + 1]], index + 2
    return name, None, [token], index + 1


def codex_app_server_plan(argv):
    """`(launch_argv, thread_start_params)` for a Codex CLI argv, else None.

    None means this argv is not `exec` / `app-server` (a python stub, or any
    other command). The caller keeps the closed-stdin launch.

    `thread/start` carries sandbox and approval only. `exec` with no approval
    flag is `approvalPolicy: never`: codex 0.160.0 logs `approval_policy=never`
    for `codex exec` even when config.toml says `on-request`, while a bare
    `app-server` thread comes up `on-request`. `never` means the server does
    not ask; it is not an accept. A stored `--ask-for-approval` value is sent
    unchanged and still not answered. `--approve-for-me` is dropped.
    The catalog default argv is `exec --sandbox workspace-write`. A stored
    `--sandbox` value is sent as `thread/start.sandbox`. `workspace-write`
    can write inside the task workspace. This plan does not add writable
    roots and drops `--add-dir`, so a write outside that workspace is not
    granted. An argv with no sandbox flag leaves `sandbox` unset, and that
    thread comes up read-only. `--dangerously-bypass-approvals-and-sandbox`
    is the measured exec effect `sandbox=danger-full-access` plus
    `approvalPolicy=never`, unless a stored `--sandbox` or
    `--ask-for-approval` already names the value. The catalog default does
    not include that flag.
    """
    if not argv:
        return None
    saw_cli = False
    positionals = [argv[0]]
    passthrough = []
    sandbox = None
    approval = None
    bypass = False
    model = None
    cwd = None
    listen = False
    index = 1
    while index < len(argv):
        token = argv[index]
        if token in {"exec", "app-server"}:
            saw_cli = True
            index += 1
            continue
        if token == "-" or (isinstance(token, str) and "{prompt}" in token):
            index += 1
            continue
        if isinstance(token, str) and not token.startswith("-"):
            positionals.append(token)
            index += 1
            continue
        name, value, _taken, index = _codex_take(argv, index)
        if name in _CODEX_SANDBOX_FLAGS and value:
            sandbox = value
            continue
        if name in _CODEX_APPROVAL_FLAGS and value:
            approval = value
            continue
        if name == "--dangerously-bypass-approvals-and-sandbox":
            bypass = True
            continue
        if name in _CODEX_MODEL_FLAGS and value:
            model = value
            continue
        if name in _CODEX_CD_FLAGS and value:
            cwd = value
            continue
        if name in _CODEX_EXEC_ONLY_VALUE_FLAGS or name in _CODEX_EXEC_ONLY_BOOL_FLAGS:
            continue
        if name == "--listen":
            if value not in {None, "stdio://"}:
                raise ValueError("codex_stdio_required")
            listen = True
            passthrough.extend(_taken)
            continue
        if name == "--stdio":
            listen = True
            passthrough.extend(_taken)
            continue
        if name in _CODEX_APP_SERVER_VALUE_FLAGS or name in _CODEX_APP_SERVER_BOOL_FLAGS:
            passthrough.extend(_taken)
            continue
        passthrough.extend(_taken)
    if not saw_cli:
        return None
    launch = [*positionals, "app-server", *passthrough]
    if not listen:
        launch.append("--listen=stdio://")
    params = {}
    if sandbox:
        params["sandbox"] = sandbox
    elif bypass:
        params["sandbox"] = "danger-full-access"
    if model:
        params["model"] = model
    if cwd:
        params["cwd"] = cwd
    # Exec does not ask. A stored approval value wins over that default.
    params["approvalPolicy"] = approval if approval else "never"
    return launch, params


def stdin_session_protocol(spec, argv):
    """Which open-stdin session this launch actually speaks, or None.

    ACP speaks when session_protocol names the registered protocol. Claude
    always speaks stream-json when the spec says so. Codex speaks app-server
    only when the argv was rewritten into that subcommand. A declared stdin
    protocol on a foreign argv does not open a JSON-RPC session.
    """
    if spec.get("session_protocol") == ACP:
        return ACP
    protocol = spec.get("stdin_protocol")
    if protocol == CLAUDE_STREAM_JSON:
        return protocol
    if protocol == CODEX_APP_SERVER and any(part == "app-server" for part in argv[1:]):
        return protocol
    return None


def user_message_frame(text, message_uuid, session_id):
    """One steer frame: user text, uuid, session. No priority.

    `priority:"now"` would background a shell or subagent and break
    process-group supervision, so the key is absent (Claude's default is the
    next tool boundary). No tools, permissions, model, or cwd.
    """
    if not isinstance(text, str) or text == "":
        raise ValueError("steer_text")
    if not isinstance(message_uuid, str) or not message_uuid:
        raise ValueError("steer_uuid")
    return {
        "type": "user",
        "message": {"role": "user", "content": text},
        "uuid": message_uuid,
        "session_id": session_id,
    }


def interrupt_frame(request_id):
    """Tier-2 interrupt on the same stdin. `cancel_queued` drops messages that
    have not been consumed so a resend does not deliver them twice."""
    return {
        "type": "control_request",
        "request_id": request_id,
        "request": {"subtype": "interrupt", "cancel_queued": True},
    }


def _json_object(line):
    try:
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        value = json.loads(line)
    except (ValueError, UnicodeError):
        return None
    return value if isinstance(value, dict) else None


# A Claude result frame reports its own terminal fact. Only these exact
# subtypes are failures; an unknown future subtype alone is neither success nor
# failure. `is_error is True` alone is enough, and one fixed short ASCII code
# keeps provider free text, secrets, and the prompt out of the receipt.
_CLAUDE_ERROR_SUBTYPES = frozenset({
    "error_during_execution",
    "error_max_turns",
    "error_max_budget_usd",
    "error_max_structured_output_retries",
})
_CLAUDE_RESULT_ERROR = "claude_result_error"


def _usage_counts(raw):
    """Bounded numeric projection. Never put arbitrary provider text in receipts."""
    if not isinstance(raw, dict):
        return {}
    keys = {"input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
            "inputTokens", "outputTokens", "cachedInputTokens", "reasoningOutputTokens", "totalTokens",
            "input", "output", "reasoning", "total", "total_tokens"}
    return {k: v for k, v in raw.items() if k in keys and type(v) is int and 0 <= v <= 10**15}


def _usage_snapshot(state, raw, dialect, *, complete=False):
    counts = _usage_counts(raw)
    if not counts:
        return
    state["usage"] = counts
    state["usage_dialect"] = dialect
    state["usage_coverage"] = "complete" if complete else "partial"
    state["usage_semantics"] = "inclusive_snapshot"


def _claude_usage(state, event):
    # result.usage is the native result snapshot, not a delta. Never add it
    # to assistant.usage or modelUsage (which can include the same subcalls).
    session = event.get("session_id")
    if not isinstance(session, str) or not session:
        return
    if state.get("usage_session_id", session) != session:
        return
    state["usage_session_id"] = session
    counts = _usage_counts(event.get("usage"))
    if not counts:
        return
    previous = state.get("usage")
    # Multiple result snapshots may have version-dependent accumulation scope.
    # Keep a known lower bound and disclose partial coverage instead of summing.
    if previous and counts != previous:
        counts = {k: max(v, previous.get(k, 0)) for k, v in counts.items()}
        state["usage_multiple_results"] = True
    _usage_snapshot(state, counts, "claude", complete=not state.get("usage_multiple_results"))
    models = event.get("modelUsage")
    if isinstance(models, dict):
        state["usage_models"] = [key[:200] for key in list(models)[:16] if isinstance(key, str)]


def opencode_usage_argv(argv):
    """Opt into native JSON only for a recognized noninteractive OpenCode run."""
    if not argv or not _opencode_family_basename(argv[0]):
        return list(argv), None
    index = 1
    while index < len(argv):
        token = argv[index]
        if token == "run":
            break
        if token == "--" or not token.startswith("-"):
            return list(argv), None
        name, equals, _ = token.partition("=")
        if equals or name in _OPENCODE_BOOL_FLAGS:
            index += 1
        elif name in _OPENCODE_VALUE_FLAGS:
            index += 2
        else:
            return list(argv), None
    else:
        return list(argv), None
    for i, value in enumerate(argv):
        if value == "--format":
            return list(argv), "opencode-json" if argv[i + 1:i + 2] == ["json"] else None
        if value.startswith("--format="):
            return list(argv), "opencode-json" if value == "--format=json" else None
    return list(argv) + ["--format", "json"], "opencode-json"


def apply_opencode_usage(state, event):
    if not isinstance(event, dict):
        return
    part = event.get("part")
    if not isinstance(part, dict):
        return
    if event.get("type") == "text" and isinstance(part.get("text"), str):
        state["result_text"] = ((state.get("result_text") or "") + part["text"])[-65536:]
    if event.get("type") != "step_finish":
        return
    key, session = part.get("id"), part.get("sessionID")
    if not isinstance(key, str) or not isinstance(session, str) or not key or not session:
        return
    if state.get("usage_session_id", session) != session:
        return
    state["usage_session_id"] = session
    seen = state.setdefault("usage_steps", set())
    if key in seen:
        return
    if len(seen) >= 10000:
        state["usage_incomplete"] = True
        return
    seen.add(key)
    raw = _usage_counts(part.get("tokens"))
    total = raw.get("total")
    if total is None:
        state["usage_incomplete"] = True
        return
    old = (state.get("usage") or {}).get("total_tokens", 0)
    _usage_snapshot(state, {"total_tokens": old + total}, "opencode",
                    complete=not state.get("usage_incomplete"))
    state["usage_semantics"] = "deduplicated_step_deltas"


def usage_receipt(state, *, finalized):
    result = {key: state[key] for key in ("usage", "usage_dialect", "usage_semantics", "usage_models") if key in state}
    result["usage_coverage"] = (state.get("usage_coverage", "unknown") if finalized
                                and not state.get("usage_incomplete") else "partial" if result else "unknown")
    return result


def apply_stream_event(state, event):
    """Fold one stdout event into the running extraction.

    Delivery is the client uuids a result event says its turn consumed:
    `user_message_uuids`, or on older CLIs that lack it (2.1.251 does) the
    single `user_message_uuid`, as the CLI's schema prescribes. The single
    field names only the last message of a merged batch, so earlier ones stay
    undelivered: an under-claim, never a false delivery. The `isReplay` echo
    is not delivery; an interrupt with `cancel_queued` can still drop it.
    A permission `control_request` is ignored: claude-stream-json does not
    declare `permission_bridge`, so this channel does not approve tools.

    A `result` also reports the native outcome for this execution: a boolean
    `is_error` true or one of the exact error subtypes is `failed`;
    `subtype=success` is `completed`; any other result clears the outcome.
    The latest result wins in both directions (no sticky failure), and
    non-result events leave it untouched. Identity is this frame's nonempty
    string `session_id` only: Claude has no thread or turn id, and result_seq
    is a local idle-close counter, not a native turn.
    """
    if not isinstance(event, dict):
        return
    kind = event.get("type")
    if kind == "control_request":
        return
    if kind != "result":
        return
    _claude_usage(state, event)
    # A later user frame belongs to a turn after this event. The session
    # compares this counter with the seq it wrote at.
    state["result_seq"] = state.get("result_seq", 0) + 1
    result = event.get("result")
    if isinstance(result, str):
        state["result_text"] = result
    uuids = event.get("user_message_uuids")
    if not isinstance(uuids, list):
        uuids = [event.get("user_message_uuid")]
    confirmed = state.setdefault("confirmed", set())
    for item in uuids:
        if isinstance(item, str) and item:
            confirmed.add(item)
    subtype = event.get("subtype")
    # The boolean identity matters: 1, "true", or any truthy object is not a
    # protocol failure. A recognized subtype fails even without the flag.
    if event.get("is_error") is True or (
            isinstance(subtype, str) and subtype in _CLAUDE_ERROR_SUBTYPES):
        status = "failed"
    elif subtype == "success":
        status = "completed"
    else:
        status = None
    session_id = event.get("session_id")
    if not (isinstance(session_id, str) and session_id):
        session_id = None
    if status is None:
        # Latest result wins: an unrecognized result clears a previous fact and
        # falls back to the existing process-exit path.
        state["native_outcome"] = None
    else:
        state["native_outcome"] = {
            "status": status,
            "error": _CLAUDE_RESULT_ERROR if status == "failed" else None,
            "session_id": session_id,
        }


def summarize_stream(blob):
    """Final result text and the set of delivered user-message uuids.

    The last `type=result` event wins. Earlier assistant chatter is not the
    result. None when the stream never produced a result event.
    """
    state = {"result_text": None, "confirmed": set()}
    for line in str(blob).splitlines():
        event = _json_object(line)
        if event is not None:
            apply_stream_event(state, event)
    return state["result_text"], set(state["confirmed"])


def steer_actions(rows, confirmed, written, seen_interrupts):
    """What to write next on the shared stdin.

    User rows are injects. An interrupt row writes `cancel_queued` and then
    only the injects whose uuids are not in `confirmed`. Already-written
    injects are not sent again until that interrupt.
    """
    actions = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("op") == "interrupt":
            key = row.get("id")
            if not isinstance(key, str) or key in seen_interrupts:
                continue
            seen_interrupts.add(key)
            actions.append(("interrupt", None))
            for earlier in rows:
                if not isinstance(earlier, dict) or earlier.get("op") != "user":
                    continue
                uid = earlier.get("uuid")
                if isinstance(uid, str) and uid not in confirmed:
                    actions.append(("user", earlier))
                    written.add(uid)
            continue
        if row.get("op") != "user":
            continue
        uid = row.get("uuid")
        if not isinstance(uid, str) or uid in written:
            continue
        actions.append(("user", row))
        written.add(uid)
    return actions


def read_steer_mailbox(directory):
    path = Path(directory) / STEER_FILE
    try:
        st = os.lstat(str(path))
    except OSError:
        return []
    if not statmod.S_ISREG(st.st_mode) or st.st_size > STEER_MAX_BYTES:
        return []
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    rows = []
    for line in raw.splitlines():
        event = _json_object(line)
        if event is not None and "priority" not in event:
            rows.append(event)
    return rows


def _append_steer_row(directory, row):
    if "priority" in row:
        raise ValueError("priority_forbidden")
    path = Path(directory) / STEER_FILE
    data = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    fd = os.open(str(path), os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def append_inject(directory, message_uuid, text):
    """Idempotent mailbox append. The line is user text plus uuid, never a priority."""
    if not isinstance(message_uuid, str) or not re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", message_uuid):
        raise ValueError("invalid_inject")
    if not isinstance(text, str) or not text.strip() or len(text.encode()) > 8000:
        raise ValueError("invalid_inject")
    text = text.strip()
    for row in read_steer_mailbox(directory):
        if row.get("op") == "user" and row.get("uuid") == message_uuid:
            if row.get("text") != text:
                raise ValueError("inject_conflict")
            return {"status": "accepted", "uuid": message_uuid}
    _append_steer_row(directory, {"op": "user", "uuid": message_uuid, "text": text})
    return {"status": "accepted", "uuid": message_uuid}


def append_interrupt(directory, interrupt_id):
    """Same mailbox as inject. The supervisor writes cancel_queued, then resends."""
    if not isinstance(interrupt_id, str) or not interrupt_id or len(interrupt_id) > 80:
        raise ValueError("invalid_interrupt")
    for row in read_steer_mailbox(directory):
        if row.get("op") == "interrupt" and row.get("id") == interrupt_id:
            return {"status": "accepted", "id": interrupt_id}
    _append_steer_row(directory, {"op": "interrupt", "id": interrupt_id})
    return {"status": "accepted", "id": interrupt_id}


def accept_inject(directory, payload):
    if not isinstance(payload, dict) or "priority" in payload:
        raise ValueError("priority_forbidden")
    interrupt_id = payload.get("interrupt")
    if interrupt_id is None:
        return append_inject(directory, payload.get("uuid"), payload.get("text"))
    # The sentence lands first. A reader never sees the interrupt without it.
    if not isinstance(interrupt_id, str) or not interrupt_id or len(interrupt_id) > 80:
        raise ValueError("invalid_interrupt")
    result = append_inject(directory, payload.get("uuid"), payload.get("text"))
    append_interrupt(directory, interrupt_id)
    return result


def resume_continuation(directory, acted_interrupts, sent_uuids):
    """Unacted interrupt ids and the user rows not yet sent to a resumed turn.

    None when no new interrupt is waiting. The text list is empty when the
    interrupt row arrived before its sentence; the caller waits rather than
    stopping the turn with nothing to continue.
    """
    fresh = []
    texts = []
    for row in read_steer_mailbox(directory):
        if not isinstance(row, dict):
            continue
        if row.get("op") == "interrupt":
            key = row.get("id")
            if isinstance(key, str) and key not in acted_interrupts:
                fresh.append(key)
            continue
        if row.get("op") != "user":
            continue
        uid = row.get("uuid")
        if isinstance(uid, str) and uid not in sent_uuids and isinstance(row.get("text"), str) and row["text"]:
            texts.append(row)
    if not fresh:
        return None
    return fresh, texts


def mark_session_resume(directory):
    """The continuation mark. Same run directory as the cancel file."""
    path = Path(directory) / SESSION_RESUME_MARK
    fd = os.open(str(path), os.O_CREAT | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def stream_idle_due(result_seq, written_at_seq, pending, idle_since, now):
    """Whether stdin may close, and the idle timestamp to keep.

    Close only after a result newer than the last frame written on this pipe,
    and only once the mailbox has nothing left to send. A write at seq N is
    not covered by result N.
    """
    if pending or not isinstance(result_seq, int) or result_seq <= written_at_seq:
        return False, None
    if idle_since is None:
        return False, now
    if now - idle_since >= STREAM_IDLE_CLOSE_S:
        return True, idle_since
    return False, idle_since


def _write_frame(proc, frame):
    """One JSON line. A priority key is a hard error, not a stripped field."""
    if not isinstance(frame, dict) or "priority" in frame:
        raise ValueError("priority_forbidden")
    request = frame.get("request")
    if isinstance(request, dict) and request.get("subtype") == "interrupt" and request.get("cancel_queued") is not True:
        raise ValueError("interrupt_requires_cancel_queued")
    proc.stdin.write(json.dumps(frame, ensure_ascii=False).encode() + b"\n")
    proc.stdin.flush()


def stream_json_session(proc, directory, spec, prompt, state, lock, stop):
    """Keep stdin open. The first prompt and later injects share this pipe.

    An interrupt row on the mailbox is not a second stop: cancel still signals
    the process group. Interrupt here is the tier-2 write on the same channel.
    """
    session_id = session_id_from_execution(spec["execution_id"])
    prompt_uuid = str(uuid.uuid5(uuid.UUID(session_id), "prompt"))
    written, seen_interrupts = set(), set()
    # The opening prompt is a frame written before any result event.
    written_at_seq = 0
    try:
        _write_frame(proc, user_message_frame(prompt, prompt_uuid, session_id))
        idle_since = None
        while not stop.is_set():
            rows = read_steer_mailbox(directory)
            with lock:
                confirmed = set(state["confirmed"])
                seq = state.get("result_seq", 0)
            actions = steer_actions(rows, confirmed, written, seen_interrupts)
            if actions:
                # Sample seq before the write. A result that lands during the
                # write is newer and may close later; this result is not.
                written_at_seq = seq
                idle_since = None
            for kind, row in actions:
                if stop.is_set():
                    break
                if kind == "interrupt":
                    _write_frame(proc, interrupt_frame(str(uuid.uuid4())))
                else:
                    _write_frame(proc, user_message_frame(row["text"], row["uuid"], session_id))
            if not actions:
                due, idle_since = stream_idle_due(
                    seq, written_at_seq, False, idle_since, time.monotonic())
                if due:
                    break
            stop.wait(0.05)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass


def codex_is_server_request(event):
    """A JSON-RPC request from the server (it has a method and an id).

    Approval, elicitation, and dynamic tool calls arrive this way. The client
    would answer them with a result. This channel never does.
    """
    return isinstance(event, dict) and isinstance(event.get("method"), str) and "id" in event and "result" not in event


def _codex_note_thread(state, thread):
    """Adopt the first thread id the server returns. A forked thread is a
    second identity and is ignored."""
    if not isinstance(thread, dict) or thread.get("forkedFromId"):
        return
    tid = thread.get("id")
    if isinstance(tid, str) and tid and not state.get("thread_id"):
        state["thread_id"] = tid


# Only these three terminal statuses are protocol facts this runner recognizes.
# Rank is the conservative merge order for conflicting notifications on one turn.
_CODEX_TERMINAL_RANK = {"completed": 0, "interrupted": 1, "failed": 2}
_CODEX_TERMINAL_ERROR = {"failed": "codex_turn_failed", "interrupted": "codex_turn_interrupted"}

# Distinguishes an omitted `threadId` key (legacy-compatible) from a key that is
# present but null. `None` cannot serve because it is also a supplied value.
_CODEX_NO_OWNER = object()


def _codex_turn_owner_ok(state, outer, turn):
    """Every supplied owner must name the one bound thread.

    An omitted owner is compatible with older stubs that do not send
    `threadId`. A supplied owner must be the bound thread's nonempty string;
    null, non-string, empty, or different values are malformed and invalidate
    the whole event.
    """
    thread_id = state.get("thread_id")
    if not (isinstance(thread_id, str) and thread_id):
        return False
    for owner in (outer, turn.get("threadId", _CODEX_NO_OWNER)):
        if owner is _CODEX_NO_OWNER:
            continue
        if not (isinstance(owner, str) and owner == thread_id):
            return False
    return True


def _codex_note_turn(state, turn, *, active, owner=_CODEX_NO_OWNER):
    """Adopt a turn identity from a start response or `turn/started`.

    A duplicate start does not reopen a finished turn or clear its outcome.
    A turn already seen in this execution is stale, and a different turn is not
    adopted while the current one is active. Only an accepted new turn clears
    the previous turn's native outcome.
    """
    if not isinstance(turn, dict) or not _codex_turn_owner_ok(state, owner, turn):
        return
    tid = turn.get("id")
    if not (isinstance(tid, str) and tid):
        return
    if state.get("turn_id") == tid:
        return
    seen = state.setdefault("turn_seen", set())
    if tid in seen:
        return
    if state.get("turn_id") and state.get("turn_active"):
        return
    seen.add(tid)
    state["turn_id"] = tid
    state["turn_active"] = bool(active)
    state["turn_completed"] = False
    state["native_outcome"] = None


def _codex_note_completed(state, params, turn):
    """Fold one `turn/completed` for the current turn only.

    A completion never adopts a new identity: its non-empty turn id must match
    the current turn, and every provided owner must match the bound thread.
    The first identity-valid completion advances the idle-close counter once;
    duplicates and hostile events do not. Recognized terminal statuses merge
    conservatively (failed > interrupted > completed); a missing or unknown
    status is not native success and never clears a known fact.
    """
    if not isinstance(turn, dict) or not _codex_turn_owner_ok(
            state, params.get("threadId", _CODEX_NO_OWNER), turn):
        return
    tid = turn.get("id")
    if not (isinstance(tid, str) and tid) or tid != state.get("turn_id"):
        return
    status = turn.get("status")
    if isinstance(status, str) and status in _CODEX_TERMINAL_RANK:
        previous = (state.get("native_outcome") or {}).get("status")
        if (previous in _CODEX_TERMINAL_RANK
                and _CODEX_TERMINAL_RANK[previous] > _CODEX_TERMINAL_RANK[status]):
            status = previous
        state["native_outcome"] = {
            "thread_id": state["thread_id"],
            "turn_id": tid,
            "status": status,
            "error": _CODEX_TERMINAL_ERROR.get(status),
        }
    if not state.get("turn_completed"):
        state["turn_completed"] = True
        state["result_seq"] = state.get("result_seq", 0) + 1
        state["turn_active"] = False


def _codex_steer_reject_fold(state, event):
    """Retire a mailbox steer's pending response; release one resend on reject.

    The caller holds the session lock. Only a JSON-RPC response object (no
    `method` key) whose exact integer `id` is pending can change `written`.
    `"error" in event` is the provider's explicit rejection; the error's
    message is never read. A matching result only retires the association and
    is not delivery. Returns True when the response was a rejection, so the
    caller does not fold its (possibly simultaneous) result into a turn.
    """
    if not isinstance(event, dict) or "method" in event:
        return False
    rid = event.get("id")
    if isinstance(rid, bool) or not isinstance(rid, int):
        return False
    pending = state.get("codex_steer_pending")
    if not isinstance(pending, dict) or rid not in pending:
        return False
    if "result" not in event and "error" not in event:
        return False
    uid = pending.pop(rid)
    if "error" not in event:
        return False
    if uid in (state.get("confirmed") or ()):
        return True
    retry_used = state.get("codex_steer_retry_used")
    written = state.get("codex_written")
    if isinstance(retry_used, set) and uid not in retry_used:
        retry_used.add(uid)
        if isinstance(written, set):
            written.discard(uid)
    return True


def apply_codex_event(state, event):
    """Fold one app-server stdout object into the shared extraction state.

    Delivery is `userMessage.clientId`, the echo of `clientUserMessageId` on
    `turn/start` and `turn/steer` (codex 0.160.0 schema). A steer response's
    `turnId` is not that echo. Server requests, including approval RPCs, are
    ignored: codex does not declare `permission_bridge`. Not approved.
    The last `agentMessage` with `phase: final_answer` is the text; a
    commentary message does not replace it.
    """
    if not isinstance(event, dict) or codex_is_server_request(event):
        return
    if _codex_steer_reject_fold(state, event):
        return
    method = event.get("method")
    if "id" in event and isinstance(event.get("result"), dict):
        result = event["result"]
        _codex_note_thread(state, result.get("thread"))
        _codex_note_turn(state, result.get("turn"), active=True)
    params = event.get("params") if isinstance(event.get("params"), dict) else {}
    if method == "thread/started":
        _codex_note_thread(state, params.get("thread"))
    elif method == "turn/started":
        _codex_note_turn(state, params.get("turn"), active=True,
                         owner=params.get("threadId", _CODEX_NO_OWNER))
    elif method == "turn/completed":
        _codex_note_completed(state, params, params.get("turn"))
    elif method == "thread/tokenUsage/updated":
        # total is cumulative for THIS thread; last is a subset. Replays and
        # late events for other threads/turns must never increment the bill.
        if (params.get("threadId") == state.get("thread_id") and state.get("thread_id")
                and params.get("turnId") == state.get("turn_id") and state.get("turn_id")):
            total = (params.get("tokenUsage") or {}).get("total") if isinstance(params.get("tokenUsage"), dict) else None
            counts = _usage_counts(total)
            previous = (state.get("usage") or {}).get("totalTokens", -1)
            if counts.get("totalTokens", -1) >= previous:
                _usage_snapshot(state, counts, "codex", complete=True)
    elif method in {"item/completed", "item/started"}:
        item = params.get("item")
        if not isinstance(item, dict):
            return
        if item.get("type") == "userMessage":
            client_id = item.get("clientId")
            if isinstance(client_id, str) and client_id:
                state.setdefault("confirmed", set()).add(client_id)
                # Confirmation wins: keep/restore written and retire any steer
                # association for this UUID. The retry quota is not reset.
                written = state.get("codex_written")
                if isinstance(written, set):
                    written.add(client_id)
                pending = state.get("codex_steer_pending")
                if isinstance(pending, dict):
                    for rid in [key for key, owner in pending.items()
                                if owner == client_id]:
                        pending.pop(rid, None)
        if method == "item/completed" and item.get("type") == "agentMessage" and isinstance(item.get("text"), str):
            if item.get("phase") == "final_answer":
                state["result_text"] = item["text"]
                state["result_final"] = True
            elif not state.get("result_final"):
                state["result_text"] = item["text"]


def acp_agent_request(event):
    """A JSON-RPC request the agent sends to the client (method and id, no result)."""
    return (isinstance(event, dict)
            and isinstance(event.get("method"), str)
            and "id" in event
            and "result" not in event
            and "error" not in event)


def acp_leave_pending(state, event):
    """ hook. Record the agent request and do not answer it.

    session/request_permission and elicitation/create arrive here, and so
    does any other agent request (fs/*, terminal/*). Nothing in this
    function writes a JSON-RPC result. A `selected` / `allow_*` outcome or
    an elicitation `accept` would approve the request; do not add one.
    """
    pending = state.setdefault("acp_pending", [])
    if len(pending) >= 20:
        return
    item = {"method": event.get("method")}
    ident = event.get("id")
    if isinstance(ident, str) or (isinstance(ident, int) and not isinstance(ident, bool)):
        item["id"] = ident
    pending.append(item)


_ACP_BRIDGE_METHODS = frozenset({"session/request_permission", "elicitation/create"})
_APPROVE_UTTERANCES = frozenset({"approve", "allow", "yes", "y", "同意", "允许", "批准", "可以"})
_DENY_UTTERANCES = frozenset({"deny", "reject", "no", "n", "拒绝", "不允许", "不同意", "不行"})


def note_acp_bridge_request(state, event):
    """Remember a bounded summary for a later chat decision. Does not answer.

    The receipt's `acp_pending` list stays method+id (`acp_leave_pending`).
    Options live here so an explicit allow can name `allow_once` and nothing
    wider. fs/* and terminal/* are not stored: answering them would read or
    run on the user's behalf.
    """
    if not acp_agent_request(event):
        return
    method = event.get("method")
    if method not in _ACP_BRIDGE_METHODS:
        return
    ident = event.get("id")
    if not (isinstance(ident, str) or (isinstance(ident, int) and not isinstance(ident, bool))):
        return
    key = str(ident)
    requests = state.setdefault("acp_requests", {})
    if key in requests or len(requests) >= 20:
        return
    params = event.get("params") if isinstance(event.get("params"), dict) else {}
    options = []
    for option in params.get("options") or []:
        if not isinstance(option, dict):
            continue
        option_id = option.get("optionId")
        kind = option.get("kind")
        if isinstance(option_id, str) and option_id and isinstance(kind, str):
            options.append({"optionId": option_id[:80], "kind": kind[:40]})
        if len(options) >= 8:
            break
    tool = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    title = tool.get("title") if isinstance(tool.get("title"), str) else ""
    if method == "elicitation/create":
        message = params.get("message") if isinstance(params.get("message"), str) else ""
        title = title or message
    requests[key] = {"id": ident, "method": method, "title": title[:200], "options": options}


def _exact_permission_word(token):
    if not isinstance(token, str) or not token or len(token) > 16:
        return None
    if any(ch.isspace() for ch in token):
        return None
    folded = token.lower()
    if token in _APPROVE_UTTERANCES or folded in _APPROVE_UTTERANCES:
        return "approve"
    if token in _DENY_UTTERANCES or folded in _DENY_UTTERANCES:
        return "deny"
    return None


def classify_permission_utterance(text, request_id=None):
    """Map one chat message to approve or deny, or None when it is not explicit.

    The whole message must be the decision word, or that word plus the request
    id. A longer sentence is ambiguous and must not allow.
    """
    if not isinstance(text, str):
        return None
    token = text.strip()
    if len(token) > 80:
        return None
    token = token.strip("。.!！?？")
    if request_id is not None:
        suffix = str(request_id).strip()
        if suffix and token.endswith(suffix) and token != suffix:
            head = token[:-len(suffix)].strip()
            named = _exact_permission_word(head)
            if named is not None:
                return named
        return _exact_permission_word(token)
    parts = token.split()
    if len(parts) == 2 and parts[1] and _exact_permission_word(parts[0]):
        return _exact_permission_word(parts[0])
    return _exact_permission_word(token)


def permission_wait_s(spec):
    raw = spec.get("permission_timeout_s") if isinstance(spec, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return PERMISSION_WAIT_S
    if not (0 < raw <= PERMISSION_WAIT_S):
        return PERMISSION_WAIT_S
    return float(raw)


def _permission_rows_from(raw):
    rows = []
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeError:
            return rows
    for line in str(raw).splitlines():
        event = _json_object(line)
        if isinstance(event, dict) and event.get("op") in {"ask", "decide"}:
            rows.append(event)
    return rows


def read_permission_rows(directory):
    path = Path(directory) / PERMISSION_FILE
    try:
        st = os.lstat(str(path))
    except OSError:
        return []
    if not statmod.S_ISREG(st.st_mode) or st.st_size > PERMISSION_MAX_BYTES:
        return []
    try:
        return _permission_rows_from(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return []


def _with_permission_file(directory, mutate):
    """Read-modify-append under an exclusive lock. `mutate(rows)` returns
    `(result, extra_row_or_None)`. The first decision for an id is not rewritten."""
    path = Path(directory) / PERMISSION_FILE
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(path), flags, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        os.lseek(fd, 0, os.SEEK_SET)
        raw = os.read(fd, PERMISSION_MAX_BYTES + 1)
        if len(raw) > PERMISSION_MAX_BYTES:
            result, extra = mutate([])
        else:
            result, extra = mutate(_permission_rows_from(raw))
        if extra is not None:
            data = (json.dumps(extra, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
            os.lseek(fd, 0, os.SEEK_END)
            os.write(fd, data)
            os.fsync(fd)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return result
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def permission_decision_row(rows, request_id):
    request_id = str(request_id)
    for row in rows:
        if row.get("op") == "decide" and str(row.get("request_id")) == request_id:
            return row
    return None


def effective_permission_decision(row):
    """What may be sent. Approve only for an explicit chat row with a message id.

    A timeout, a denial, or an ambiguous row is a denial. Missing is still pending.
    """
    if not isinstance(row, dict) or row.get("op") != "decide":
        return None
    decision = row.get("decision")
    source = row.get("source")
    message_id = row.get("message_id")
    if (decision == "approve" and source == "chat"
            and isinstance(message_id, str) and message_id):
        return "approve"
    if decision == "deny" and source in {"chat", "timeout"}:
        return "deny"
    if decision is not None or source is not None:
        return "deny"
    return None


def permission_grants_allow(rows, request_id):
    """True only when a recorded chat decision explicitly approves this id."""
    return effective_permission_decision(permission_decision_row(rows, request_id)) == "approve"


def append_permission_ask(directory, detail):
    request_id = str(detail["id"])

    def mutate(rows):
        for row in rows:
            if row.get("op") == "ask" and str(row.get("request_id")) == request_id:
                return row, None
        extra = {"op": "ask", "request_id": request_id, "method": detail["method"],
                 "title": detail.get("title") or "", "options": list(detail.get("options") or [])}
        return extra, extra

    return _with_permission_file(directory, mutate)


def append_permission_decision(directory, request_id, decision, *, source, message_id=None):
    """Append one decision. The first row for this id wins; a later one cannot
    upgrade a denial into an allow, and a timeout cannot approve."""
    request_id = str(request_id)
    if decision not in {"approve", "deny"}:
        raise ValueError("permission_decision")
    if source == "timeout":
        if decision != "deny":
            raise ValueError("timeout_cannot_approve")
        if message_id is not None:
            raise ValueError("timeout_cannot_approve")
    elif source == "chat":
        if not isinstance(message_id, str) or not message_id:
            raise ValueError("permission_message")
    else:
        raise ValueError("permission_source")

    def mutate(rows):
        existing = permission_decision_row(rows, request_id)
        if existing is not None:
            return existing, None
        extra = {"op": "decide", "request_id": request_id, "decision": decision, "source": source}
        if message_id is not None:
            extra["message_id"] = message_id
        return extra, extra

    return _with_permission_file(directory, mutate)


def _allow_once_option(options):
    """The option id whose kind is allow_once. allow_always is never selected."""
    if not isinstance(options, list):
        return None
    for option in options:
        if not isinstance(option, dict) or option.get("kind") != "allow_once":
            continue
        option_id = option.get("optionId")
        if isinstance(option_id, str) and option_id and option_id != "allow_always":
            return option_id
    return None


def acp_permission_frame(detail, decision):
    """JSON-RPC result for one agent request. Not a new request.

    Approve selects allow_once only. Anything else is a denial: cancelled for
    a permission prompt, declined for elicitation (no form content is collected).
    fs/* and terminal/* return None so they stay unanswered.
    """
    ident = detail.get("id")
    method = detail.get("method")
    if method == "session/request_permission":
        if decision == "approve":
            option_id = _allow_once_option(detail.get("options"))
            if option_id is None:
                outcome = {"outcome": "cancelled"}
            else:
                outcome = {"outcome": "selected", "optionId": option_id}
        else:
            outcome = {"outcome": "cancelled"}
        return {"jsonrpc": "2.0", "id": ident, "result": {"outcome": outcome}}
    if method == "elicitation/create":
        return {"jsonrpc": "2.0", "id": ident, "result": {"outcome": {"outcome": "declined"}}}
    return None


def _remember_permission_sent(state, lock, detail, decision, source, frame):
    outcome = (frame.get("result") or {}).get("outcome") or {}
    sent = outcome.get("outcome")
    if sent == "selected" and not (decision == "approve" and source == "chat"):
        return
    item = {"request_id": str(detail["id"]), "method": detail.get("method"),
            "decision": decision, "source": source, "outcome": sent}
    if sent == "selected":
        item["option_id"] = outcome.get("optionId")
    with lock:
        rows = state.setdefault("permission_decisions", [])
        if any(row.get("request_id") == item["request_id"] for row in rows):
            return
        if len(rows) < 20:
            rows.append(item)


def _bridge_acp_permissions(proc, directory, state, lock, answered, asked_at, wait_s):
    """Surface new permission prompts and write back one result per decision.

    An unanswered prompt stays pending until `wait_s`, then a denial is written.
    Approve is sent only when the file holds an explicit chat decision.
    """
    now = time.monotonic()
    with lock:
        requests = {key: dict(value) for key, value in (state.get("acp_requests") or {}).items()}
    for key, detail in requests.items():
        if key in answered:
            continue
        method = detail.get("method")
        frame = None
        effect = None
        source = None
        if method == "session/request_permission":
            if key not in asked_at:
                asked_at[key] = now
                append_permission_ask(directory, detail)
            row = permission_decision_row(read_permission_rows(directory), key)
            if row is None and now - asked_at[key] >= wait_s:
                row = append_permission_decision(directory, key, "deny", source="timeout")
            if row is None:
                continue
            effect = effective_permission_decision(row)
            if effect is None:
                continue
            source = row.get("source") if row.get("source") in {"chat", "timeout"} else "timeout"
            if effect != "approve":
                effect = "deny"
            frame = acp_permission_frame(detail, effect)
        elif method == "elicitation/create":
            if key not in asked_at:
                asked_at[key] = now
            if now - asked_at[key] < wait_s:
                continue
            effect, source = "deny", "timeout"
            frame = acp_permission_frame(detail, "deny")
        if frame is None or effect is None:
            continue
        outcome = (frame.get("result") or {}).get("outcome") or {}
        if outcome.get("outcome") == "selected" and not (effect == "approve" and source == "chat"):
            continue
        _write_frame(proc, frame)
        answered.add(key)
        _remember_permission_sent(state, lock, detail, effect, source, frame)


def apply_acp_event(state, event):
    """Fold one ACP stdout object into the shared extraction state.

    The answer is the concatenation of `agent_message_chunk` text. A thought
    chunk is not the answer. `session/prompt`'s `stopReason` ends the turn.
    Agent requests are left pending by `acp_leave_pending`.
    """
    if not isinstance(event, dict):
        return
    if acp_agent_request(event):
        acp_leave_pending(state, event)
        note_acp_bridge_request(state, event)
        return
    pending = state.get("pending_rpc")
    if isinstance(pending, dict) and "id" in event and event.get("id") == pending.get("id"):
        if "error" in event or not isinstance(event.get("result"), dict):
            state["acp_failed"] = True
            state["pending_rpc"] = None
            return
        result = event["result"]
        method = pending.get("method")
        if method == "initialize":
            if result.get("protocolVersion") == ACP_PROTOCOL_VERSION:
                state["initialized"] = True
            else:
                state["acp_failed"] = True
        elif method == "session/new":
            session_id = result.get("sessionId")
            if isinstance(session_id, str) and session_id:
                state["acp_session_id"] = session_id
            else:
                state["acp_failed"] = True
        elif method == "session/prompt":
            state["result_seq"] = state.get("result_seq", 0) + 1
            reason = result.get("stopReason")
            if isinstance(reason, str) and reason:
                state["stop_reason"] = reason
        state["pending_rpc"] = None
        return
    if event.get("method") != "session/update":
        return
    params = event.get("params") if isinstance(event.get("params"), dict) else {}
    update = params.get("update") if isinstance(params.get("update"), dict) else {}
    if update.get("sessionUpdate") != "agent_message_chunk":
        return
    content = update.get("content") if isinstance(update.get("content"), dict) else {}
    if content.get("type") == "text" and isinstance(content.get("text"), str):
        state["result_text"] = (state.get("result_text") or "") + content["text"]


def apply_stdin_event(protocol, state, event):
    if protocol == CODEX_APP_SERVER:
        apply_codex_event(state, event)
    elif protocol == ACP:
        apply_acp_event(state, event)
    else:
        apply_stream_event(state, event)


def _acp_rpc(proc, method, params, request_id):
    """One ACP JSON-RPC request. No approval outcome and no priority."""
    frame = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        frame["params"] = params
    _write_frame(proc, frame)


def _acp_call(proc, state, lock, method, params, request_id):
    """Remember the id before the write so the response cannot land first."""
    with lock:
        state["pending_rpc"] = {"id": request_id, "method": method}
    _acp_rpc(proc, method, params, request_id)


def acp_session(proc, directory, spec, prompt, state, lock, stop):
    """One ACP turn on the stdin the supervisor already owns.

    initialize, then session/new, then one session/prompt whose text is a
    single text block. Client capabilities do not offer fs or terminal.
    Permission and elicitation requests are recorded by `acp_leave_pending`.
    When the spec declares `permission_bridge: chat`, a permission prompt is
    written beside this run and the JSON-RPC result is sent only after an
    explicit chat decision, or a denial when that wait expires. The mailbox
    is not read: this is not an online inject.
    """
    cwd = spec.get("cwd")
    if not isinstance(cwd, str) or cwd == "":
        raise ValueError("acp_cwd")
    if not os.path.isabs(cwd):
        cwd = os.path.abspath(cwd)
    if not isinstance(prompt, str) or prompt == "":
        raise ValueError("steer_text")
    request_id = 1
    phase = "initialize"
    prompt_sent = False
    written_at_seq = 0
    idle_since = None
    answered = set()
    asked_at = {}
    bridge = spec.get("permission_bridge") == PERMISSION_BRIDGE_CHAT
    wait_s = permission_wait_s(spec)
    try:
        while not stop.is_set():
            with lock:
                failed = bool(state.get("acp_failed"))
                initialized = bool(state.get("initialized"))
                session_id = state.get("acp_session_id")
                waiting = state.get("pending_rpc") is not None
                seq = state.get("result_seq", 0)
            if failed:
                break
            if phase == "initialize":
                if initialized:
                    phase = "new"
                elif not waiting:
                    _acp_call(proc, state, lock, "initialize", {
                        "protocolVersion": ACP_PROTOCOL_VERSION,
                        "clientCapabilities": {
                            "fs": {"readTextFile": False, "writeTextFile": False},
                            "terminal": False,
                        },
                        "clientInfo": {"name": "pangpang", "version": "0"},
                    }, request_id)
                    request_id += 1
            elif phase == "new":
                if isinstance(session_id, str) and session_id:
                    phase = "prompt"
                elif not waiting:
                    _acp_call(proc, state, lock, "session/new", {
                        "cwd": cwd,
                        "mcpServers": [],
                    }, request_id)
                    request_id += 1
            elif not prompt_sent:
                _acp_call(proc, state, lock, "session/prompt", {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": prompt}],
                }, request_id)
                request_id += 1
                prompt_sent = True
                written_at_seq = seq
                idle_since = None
            else:
                if bridge:
                    _bridge_acp_permissions(
                        proc, directory, state, lock, answered, asked_at, wait_s)
                due, idle_since = stream_idle_due(
                    seq, written_at_seq, False, idle_since, time.monotonic())
                if due:
                    break
            stop.wait(0.05)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass


def _open_stdin_session(protocol):
    """The open-stdin loop for a protocol string the runner implements."""
    if protocol == CLAUDE_STREAM_JSON:
        return stream_json_session
    if protocol == CODEX_APP_SERVER:
        return codex_app_server_session
    if protocol == ACP:
        return acp_session
    raise ValueError("session_protocol_unsupported:" + str(protocol))


def _codex_rpc(proc, method, params, request_id):
    """One app-server message. No `jsonrpc` header (the CLI omits it) and no
    priority, approval decision, or sandbox override on a steer."""
    frame = {"method": method}
    if request_id is not None:
        frame["id"] = request_id
    if params is not None:
        frame["params"] = params
    _write_frame(proc, frame)


def codex_turn_input(text, message_id):
    """User text only. No tools, permissions, model, cwd, or priority."""
    if not isinstance(text, str) or text == "":
        raise ValueError("steer_text")
    if not isinstance(message_id, str) or not message_id:
        raise ValueError("steer_uuid")
    return [{"type": "text", "text": text}], message_id


def codex_app_server_session(proc, directory, spec, prompt, state, lock, stop):
    """Keep stdin open on `codex app-server`. The first prompt is `turn/start`.
    A later mailbox row is `turn/steer` on that same turn, or another
    `turn/start` on the same thread once the turn has completed. `thread/fork`
    is never sent. The thread id is whatever `thread/start` returns."""
    plan = codex_app_server_plan(spec.get("argv") or [])
    thread_params = dict(plan[1]) if plan else {"approvalPolicy": "never"}
    prompt_uuid = str(uuid.uuid5(
        uuid.UUID(session_id_from_execution(spec["execution_id"])), "prompt"))
    request_id = 1
    try:
        _codex_rpc(proc, "initialize", {
            "clientInfo": {"name": "pangpang", "title": "PangPang", "version": "0"},
        }, request_id)
        request_id += 1
        _codex_rpc(proc, "initialized", {}, None)
        _codex_rpc(proc, "thread/start", thread_params, request_id)
        request_id += 1
        written, seen_interrupts = set(), set()
        # The reader folds rejects under this same lock; it must see the same
        # `written` set the session selects from.
        with lock:
            state["codex_written"] = written
            state["codex_steer_pending"] = {}
            state["codex_steer_retry_used"] = set()
        written_at_seq = 0
        prompt_sent = False
        awaiting_turn = False
        hold_injects = False
        idle_since = None
        while not stop.is_set():
            with lock:
                thread_id = state.get("thread_id")
                turn_id = state.get("turn_id")
                turn_active = bool(state.get("turn_active"))
                seq = state.get("result_seq", 0)
            if turn_active:
                awaiting_turn = False
            if hold_injects and not turn_active:
                hold_injects = False
            if thread_id and not prompt_sent:
                user_input, _ = codex_turn_input(prompt, prompt_uuid)
                _codex_rpc(proc, "turn/start", {
                    "threadId": thread_id,
                    "input": user_input,
                    "clientUserMessageId": prompt_uuid,
                }, request_id)
                request_id += 1
                prompt_sent = True
                awaiting_turn = True
                written_at_seq = seq
                idle_since = None
            actions = []
            mailbox_ready = (
                prompt_sent and thread_id and not awaiting_turn and not hold_injects
                and (turn_active or seq > 0))
            if mailbox_ready:
                rows = read_steer_mailbox(directory)
                # Selection mutates `written`; the reader folds on the same lock.
                with lock:
                    confirmed = set(state.get("confirmed") or ())
                    actions = steer_actions(rows, confirmed, written, seen_interrupts)
            defer_resend = False
            admitted = False
            admitted_seq = None
            for index, (kind, row) in enumerate(actions):
                if stop.is_set():
                    break
                if kind == "interrupt":
                    # An explicit interrupt keeps its existing resend rule. It
                    # is control driven and neither consumes nor refreshes the
                    # automatic quota below. Sample turn route/active and seq
                    # under one lock: a completion that landed since the loop
                    # top must not send against a finished turn or advance the
                    # idle baseline for a no-op.
                    defer_resend = True
                    hold_injects = True
                    with lock:
                        now_turn = state.get("turn_id")
                        now_active = bool(state.get("turn_active"))
                        now_seq = state.get("result_seq", 0)
                    if now_active and isinstance(now_turn, str):
                        _codex_rpc(proc, "turn/interrupt", {
                            "threadId": thread_id, "turnId": now_turn,
                        }, request_id)
                        request_id += 1
                        admitted = True
                        admitted_seq = now_seq
                    continue
                uid = row["uuid"]
                if defer_resend:
                    # Deferred until the turn ends. A confirmation that landed
                    # since selection wins: keep or restore written; the retry
                    # quota is untouched either way.
                    with lock:
                        if uid in (state.get("confirmed") or ()):
                            written.add(uid)
                        else:
                            written.discard(uid)
                        pending = state.get("codex_steer_pending")
                        if isinstance(pending, dict):
                            for old_id, owner in list(pending.items()):
                                if owner == uid:
                                    pending.pop(old_id, None)
                    continue
                user_input, _ = codex_turn_input(row["text"], uid)
                # One critical section: confirmed recheck, route and result
                # seq snapshot, old association retirement, new registration.
                # The pipe write happens after the lock is released.
                with lock:
                    if uid in (state.get("confirmed") or ()):
                        # Confirmed while selected: keep it written, send
                        # nothing, and do not advance the idle-close counter.
                        continue
                    now_turn = state.get("turn_id")
                    now_active = bool(state.get("turn_active"))
                    now_seq = state.get("result_seq", 0)
                    # A new attempt for this UUID supersedes an older steer
                    # association, whether or not it will be a steer.
                    pending = state.get("codex_steer_pending")
                    if isinstance(pending, dict):
                        for old_id, owner in list(pending.items()):
                            if owner == uid:
                                pending.pop(old_id, None)
                        if now_active and isinstance(now_turn, str):
                            # Register before the frame: an immediate error
                            # must find this id.
                            pending[request_id] = uid
                if now_active and isinstance(now_turn, str):
                    _codex_rpc(proc, "turn/steer", {
                        "threadId": thread_id,
                        "expectedTurnId": now_turn,
                        "input": user_input,
                        "clientUserMessageId": uid,
                    }, request_id)
                    request_id += 1
                    admitted = True
                    admitted_seq = now_seq
                    continue
                _codex_rpc(proc, "turn/start", {
                    "threadId": thread_id,
                    "input": user_input,
                    "clientUserMessageId": uid,
                }, request_id)
                request_id += 1
                awaiting_turn = True
                admitted = True
                admitted_seq = now_seq
                for later_kind, later_row in actions[index + 1:]:
                    if later_kind == "user" and isinstance(later_row, dict):
                        later_uid = later_row.get("uuid")
                        with lock:
                            # Confirmation wins here too: restore written
                            # rather than dropping an already confirmed UUID.
                            if later_uid in (state.get("confirmed") or ()):
                                written.add(later_uid)
                            else:
                                written.discard(later_uid)
                            pending = state.get("codex_steer_pending")
                            if isinstance(pending, dict):
                                for old_id, owner in list(pending.items()):
                                    if owner == later_uid:
                                        pending.pop(old_id, None)
                break
            if admitted:
                # The frame was admitted under this snapshot; a result older
                # than it cannot close the pipe, but a completion that landed
                # between the loop snapshot and this admission can.
                if admitted_seq is not None:
                    written_at_seq = admitted_seq
                idle_since = None
            else:
                due, idle_since = stream_idle_due(
                    seq, written_at_seq, False, idle_since, time.monotonic())
                if due and prompt_sent:
                    break
            stop.wait(0.05)
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        with lock:
            pending = state.get("codex_steer_pending")
            if isinstance(pending, dict):
                pending.clear()
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass


def _consume_stream_lines(pending, block, final=False):
    data = pending + block
    lines, start = [], 0
    while True:
        cut = data.find(b"\n", start)
        if cut < 0:
            break
        lines.append(data[start:cut])
        start = cut + 1
    rest = data[start:]
    if final and rest:
        lines.append(rest)
        rest = b""
    return rest, lines


def verify_required_outputs(required_outputs, output_dir, roots):
    """ HARD deliverable contract. Each entry MUST resolve to a real, non-empty
    file produced INSIDE this execution's output boundary (output_dir =
    $XPP_OUTPUT_DIR). A pre-existing same-named file in cwd does NOT satisfy it:
    provenance — "a file exists" is not "this run produced it". Returns per-item
    EVIDENCE only ({output, present, detail}); it NEVER decides the receipt status
    (the control plane adjudicates business success from this). Pure + local:
    O(#required_outputs) stat, no scan, no network, no watcher.

    Hardened: entries are resolved through `checked` (in allowed_roots, symlinks
    resolved). output_dir is resolved the same way, once, and then relative_to
    confines the candidate, so neither an absolute path, a `..` escape, nor a
    symlink pointing outside the boundary can be claimed as a produced deliverable.
    An unresolved output_dir (symlinked parent such as /var -> /private/var) would
    raise ValueError for a file that is actually inside the boundary."""
    results = []
    # Same resolution checked() applies to the candidate (expanduser + resolve,
    # strict=False). Once, before the loop. relative_to still confines.
    out = None if output_dir is None else Path(output_dir).expanduser().resolve(strict=False)
    for raw in required_outputs or []:
        present, detail = False, None
        try:
            if out is None:
                detail = "no_output_dir"
            else:
                cand = str(raw)
                full = Path(cand) if os.path.isabs(cand) else (out / cand)
                resolved = checked(str(full), roots, False) # in-root, symlinks resolved
                resolved.relative_to(out) # must stay inside the execution boundary
                if resolved.is_file() and resolved.stat().st_size > 0:
                    present = True
                else:
                    detail = "missing_or_empty"
        except (ValueError, OSError, RuntimeError) as error:
            detail = type(error).__name__
        # Echo the FULL contract string as identity (capped at the 512-char admission
        # bound, never 200). Two distinct declared paths can share a long common
        # prefix; a 200-char key would collide them and let one present file whitewash
        # a different missing one. The 512 cap mirrors submit_task's
        # per-item limit, so for every admissible contract this is the exact string.
        results.append({"output": str(raw)[:512], "present": present, "detail": detail})
    return results



def command(argv, timeout=15):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=timeout).returncode


def _detect_supervision(allow_pgroup=False):
    """Probe the STRONGEST process-tree containment this host can actually perform,
    by real operation — never by parsing a kernel version string.

    - Windows: Job Object (windows_job) — unconditional strong.
    - Linux: if a throwaway `systemd-run --user --scope` scope can be created AND
      its cgroup exposes cgroup.kill, this host can contain+whole-tree-kill an
      accidental process tree -> 'linux-cgroup-cooperative' (L0-gated at route).
    - macOS / Linux without cgroup: 'posix-pgroup-cooperative' ONLY when the host
      operator recorded the current risk consent (allow_pgroup). It proves just
      that the CLI's process group is empty; a setsid/double-fork descendant
      escapes it (L0-gated at route). Without consent the legacy labels remain
      ('macos-pgroup-postverify' / 'posix-process-group', always rejected), so the
      runner never silently falls back to the group tier.
    - other POSIX: 'posix-process-group'."""
    if os.name == "nt":
        return "windows-job-object"
    if sys.platform.startswith("linux") and _probe_linux_cgroup_scope():
        return "linux-cgroup-cooperative"
    if (allow_pgroup and (sys.platform == "darwin" or sys.platform.startswith("linux"))
            and _unreaped_exit_supported()):
        return PGROUP_COOPERATIVE
    if sys.platform == "darwin":
        return "macos-pgroup-postverify"
    return "posix-process-group"


def _probe_linux_cgroup_scope():
    """Real capability test: create a transient user scope running /bin/true and
    confirm its cgroup carries cgroup.kill. Best-effort; any failure => not capable
    (falls back to the always-rejected posix label). Leaves no residue."""
    if not shutil.which("systemd-run"):
        return False
    unit = "xpp-probe-" + os.urandom(4).hex()
    try:
        rc = subprocess.run(
            ["systemd-run", "--user", "--scope", "--quiet", "--collect",
             "--property=Delegate=yes", "--unit=" + unit, "/bin/true"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=15).returncode
        if rc != 0:
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    # A live scope for /bin/true is too short to introspect; instead confirm the
    # cgroup2 controller filesystem and cgroup.kill feature exist at the user
    # delegated root (the same primitive the real scope will use).
    try:
        uid = os.getuid()
        base = "/sys/fs/cgroup/user.slice/user-%d.slice/user@%d.service" % (uid, uid)
        return os.path.isdir(base) and _cgroup_kill_supported()
    except OSError:
        return False


def _cgroup_kill_supported():
    """cgroup.kill exists on any populated user scope (kernel >=5.14). Detect by
    presence on an existing session/app scope, not by version number."""
    root = "/sys/fs/cgroup/user.slice"
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            if "cgroup.kill" in filenames:
                return True
            # bound the walk — user hierarchies are shallow
            if dirpath.count("/") - root.count("/") > 4:
                dirnames[:] = []
    except OSError:
        return False
    return False


def _receipt_supervision(job, pgroup=False):
    """Label the supervision actually used for THIS run, from the job instance.
    pgroup => the consented L0 process-group tier; None => bare process group; a
    LinuxJob (has.cgroup attr) => cgroup scope; else a Windows Job Object."""
    if pgroup:
        return PGROUP_COOPERATIVE
    if job is None:
        return "posix-process-group"
    if hasattr(job, "cgroup"):
        return "linux-cgroup-cooperative"
    return "windows-job-object"


def _enforce_pinned_digests(spec):
    """Refuse to spawn when a catalog pin does not match the file that would run.
    Absent pins change nothing. A missing file is a mismatch."""
    for item in spec.get("pinned_digests") or []:
        path = str(item.get("path") or "")
        expected = str(item.get("sha256") or "")
        actual = ""
        try:
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
            actual = digest.hexdigest()
        except OSError:
            actual = ""
        if not expected or actual != expected:
            raise ValueError("binary_digest_mismatch")


def probe(spec):
    binary = shutil.which(spec["argv"][0])
    if not binary:
        return {"available": False, "reason": "binary_not_found"}
    with tempfile.TemporaryFile() as out:
        result = subprocess.run(spec.get("probe_argv", [binary, "--version"]),
                                stdout=out, stderr=subprocess.STDOUT, timeout=15)
        out.seek(0)
        version = out.read(4096).decode(errors="replace")
    return {"available": result.returncode == 0, "binary": binary,
            "version": version, "os": platform.system(),
            "supervision": _detect_supervision(spec.get("allow_pgroup_cooperative") is True)}


def group_alive(pgid):
    """True unless the OS CONFIRMS no process is left in the group. A permission or
    other observation error cannot prove emptiness, so it reads as alive (fail
    closed: the run then stays unknown and keeps its claims)."""
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _unreaped_exit_supported():
    """Can this host observe a child's exit WITHOUT reaping it? Required by the
    group tier: while the exited leader stays an unreaped zombie its pid — which
    is also the pgid — cannot be reused, so a group signal cannot hit an unrelated
    new group. Linux: waitid(WNOWAIT). macOS (os.waitid only from Python 3.13):
    kqueue EVFILT_PROC NOTE_EXIT."""
    if hasattr(os, "waitid") and hasattr(os, "WNOWAIT"):
        return True
    import select
    return hasattr(select, "kqueue") and hasattr(select, "KQ_NOTE_EXIT")


def _exit_watcher(pid):
    """Callable: True once child `pid` has exited, never reaping it."""
    if hasattr(os, "waitid") and hasattr(os, "WNOWAIT"):
        def exited():
            try:
                return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None
            except ChildProcessError:
                return True
        return exited
    import select
    kq = select.kqueue()
    try:
        kq.control([select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                                  fflags=select.KQ_NOTE_EXIT)], 0, 0)
    except OSError:
        kq.close()
        return lambda: True # ESRCH: the child is already exiting
    done = [False]

    def exited():
        if not done[0] and kq.control(None, 1, 0):
            done[0] = True
            kq.close()
        return done[0]
    return exited


def _settle_process_group(proc, why=None):
    """Bounded group cleanup for the L0 process-group tier. The leader has exited
    but is NOT reaped yet, so SIGKILL to -pgid can only reach this run's group.
    Only after that is the leader reaped; emptiness is then observed with signal 0
    alone (never another kill, so a later reuse of the number is never signalled).
    True only when the OS confirms the group is empty — which proves nothing about
    descendants that left the group (setsid / double fork).

    EPERM from that SIGKILL means no member could be signalled (POSIX kill(2)).
    macOS returns it when the only member is this run's own unreaped zombie
    leader. It is not taken as proof of anything: the leader is reaped and the
    signal-0 check below decides, where a member we may not signal still reads
    as alive.

    `why`, when given, receives the steps that produced False so the receipt can
    name them. Diagnostics only: the result is the same with or without it."""
    steps = []
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        steps.append("killpg_EPERM")
    except OSError as error:
        if why is not None:
            why.append("killpg_" + errno.errorcode.get(error.errno, str(error.errno)))
        return False
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        if why is not None:
            why.extend(steps + ["leader_wait_timeout"])
        return False
    for _ in range(30):
        if not group_alive(proc.pid):
            return True
        time.sleep(.1)
    if why is not None:
        why.extend(steps)
        # group_alive() folds "a member exists" and "cannot observe" into True;
        # one more signal-0 read tells them apart for the receipt.
        try:
            os.killpg(proc.pid, 0)
            why.append("group_alive_after_3s")
        except ProcessLookupError:
            why.append("group_empty_after_deadline")
        except OSError as error:
            why.append("group_probe_" + errno.errorcode.get(error.errno, str(error.errno)))
    return False


# --- OS process facts -------------------
# The coordinator observes a DETACHED attempt through the OS, in-process: no
# spawn. A bare pid is NOT attempt identity (it is reused); callers combine
# these facts with attempt fencing (cmdline match / start-time window) before
# drawing a liveness conclusion.

def process_alive(pid):
    """Three-state OS liveness. Returns:
      True — a process with this pid exists right now (OS-confirmed);
      False — CONFIRMED gone (the OS says no such process);
      None — UNAVAILABLE: the observation itself failed (permission/handle/OS
               error), so liveness is unknowable this instant. A None must NEVER
               be treated as 'dead' by callers (that would manufacture a spurious
               unknown); it is an observation failure -> keep observing.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        ERROR_INVALID_PARAMETER = 87 # no such pid -> confirmed dead
        ERROR_ACCESS_DENIED = 5 # exists but not queryable -> alive
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            # Distinguish a live process from a signalled-exit zombie handle.
            code = wintypes.DWORD()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel32.CloseHandle(handle)
            if not ok:
                return None # could not read exit state: unavailable, not dead
            STILL_ACTIVE = 259
            return code.value == STILL_ACTIVE
        err = ctypes.get_last_error()
        if err == ERROR_INVALID_PARAMETER:
            return False # no such process: confirmed dead
        if err == ERROR_ACCESS_DENIED:
            return True # exists, owned by another context
        return None # any other OpenProcess failure: unavailable
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False # confirmed gone
    except PermissionError:
        return True # exists but owned by someone else
    except OSError:
        return None # observation failed: unavailable, not dead
    return True


def process_started_at(pid):
    """Best-effort process start time (unix seconds); None when unavailable.
    Fences pid reuse: a reused pid's start time falls outside the attempt window."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None

        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        try:
            creation, exit_t, kernel_t, user_t = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
            if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_t),
                                            ctypes.byref(kernel_t), ctypes.byref(user_t)):
                return None
            ft = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            # 100ns ticks since 1601-01-01 -> unix seconds
            return ft / 10_000_000.0 - 11_644_473_600.0
        finally:
            kernel32.CloseHandle(handle)
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            raw = f.read().decode("ascii", errors="replace")
        # field 22 (starttime, clock ticks since boot); comm (field 2) may hold
        # spaces/parens, so split after the last ')'. rest[0] == state (field 3).
        rest = raw.rsplit(")", 1)[1].split()
        hz = os.sysconf("SC_CLK_TCK")
        btime = None
        with open("/proc/stat", "rb") as f:
            for line in f:
                if line.startswith(b"btime "):
                    btime = int(line.split()[1])
                    break
        if btime is None:
            return None
        return btime + int(rest[19]) / hz
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def process_cmdline(pid):
    """argv list, or None when the platform does not expose it cheaply."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            raw = f.read(8192)
        args = [a.decode("utf-8", errors="replace") for a in raw.split(b"\0") if a]
        return args or None
    except OSError:
        return None


def is_supervisor_cmdline(args, directory):
    """Definitive local attempt identity: the supervisor's argv is exactly
    [python, <...>/runner.py, run, <directory>], and the run directory is unique
    per execution_id — so a cmdline match cannot be a reused pid (A4)."""
    if not args or len(args) < 4:
        return False
    if os.path.basename(args[1]).replace(".py", "") != "runner" or args[2] != "run":
        return False
    try:
        return os.path.realpath(args[3]) == os.path.realpath(str(directory))
    except OSError:
        return False


def request_cancel(directory):
    """Durable cancel for one attempt. The first call creates the file; a later
    call leaves it in place, so the grace clock (first observation inside the
    running supervisor) is not moved and the signal is not repeated."""
    path = Path(directory) / "cancel"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return True


def _signal_group(pid, sig):
    """Signal the executor's process group. ProcessLookupError means it is
    already gone. Any other OS error propagates: a failed signal is not a stop."""
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        return False
    return True


# Chat prose uses the same byte cap as service.text. A longer block is split
# into several messages; it is not truncated and it is not a new model call.
NARRATION_TEXT_LIMIT = 16000
NARRATION_FILE = "narration.jsonl"
NARRATION_MAX_BYTES = 1024 * 1024
NARRATION_REPORT_LIMIT = 8
# Adjacent complete text blocks at or under this size, with no tool or
# thinking event between them, become one reply. Longer blocks stay separate.
_NARRATION_SHORT = 280


def _load_redactor():
    """The log redactor. Script launch imports the sibling; the package imports
    the module. Both are the same class."""
    try:
        from .redaction import Redactor
    except ImportError:
        from redaction import Redactor
    return Redactor


def redact_prose(text, secrets):
    """Run one complete prose string through the log redactor.

    The unsanitized string is not returned. A secret that sits wholly in the
    text becomes ``[REDACTED]``, the same replacement the run log uses.
    """
    if not isinstance(text, str) or not text:
        return ""
    values = [item for item in (secrets or []) if isinstance(item, str) and item]
    if not values:
        return text
    redactor = _load_redactor()(values)
    raw = redactor.feed(text.encode("utf-8"), final=True)
    return raw.decode("utf-8", errors="replace")


def split_prose(text):
    """Split user-visible prose into pieces service.text would accept.

    Whitespace-only input yields nothing. A cut stays on a UTF-8 boundary.
    """
    if not isinstance(text, str):
        return []
    text = text.strip()
    pieces = []
    while text:
        raw = text.encode("utf-8")
        if len(raw) <= NARRATION_TEXT_LIMIT:
            pieces.append(text)
            break
        cut = NARRATION_TEXT_LIMIT
        while cut > 0 and raw[cut] & 0xC0 == 0x80:
            cut -= 1
        if cut <= 0:
            cut = NARRATION_TEXT_LIMIT
        piece = raw[:cut].decode("utf-8", errors="ignore").strip()
        text = raw[cut:].decode("utf-8", errors="ignore").strip()
        if piece:
            pieces.append(piece)
        if not text:
            break
    return pieces


def _claude_assistant_text(event):
    """Text of one complete ``type=assistant`` message, or None.

    Thinking, tool_use, tool results, and blank text are not prose. A string
    body is the text. A block list contributes only ``type=text`` parts.
    """
    if event.get("type") != "assistant" or not isinstance(event.get("message"), dict):
        return None
    content = event["message"].get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts = []
        for block in content:
            if (isinstance(block, dict) and block.get("type") == "text"
                    and isinstance(block.get("text"), str)):
                parts.append(block["text"])
        text = "".join(parts)
    else:
        return None
    if not text.strip():
        return None
    return text


def _codex_assistant_text(event):
    """Text of one completed ``agentMessage``, or None.

    ``item/started`` is not complete. Command items and blank text are not prose.
    Commentary and final_answer share this path; the receipt still prefers
    final_answer on its own.
    """
    if event.get("method") != "item/completed":
        return None
    params = event.get("params")
    item = params.get("item") if isinstance(params, dict) else None
    if not isinstance(item, dict) or item.get("type") != "agentMessage":
        return None
    text = item.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    return text


def acp_chunk_text(event):
    """One ``agent_message_chunk`` fragment, or None.

    A thought chunk is not the answer. An empty fragment is not text.
    """
    if not isinstance(event, dict) or event.get("method") != "session/update":
        return None
    params = event.get("params") if isinstance(event.get("params"), dict) else {}
    update = params.get("update") if isinstance(params.get("update"), dict) else {}
    if update.get("sessionUpdate") != "agent_message_chunk":
        return None
    content = update.get("content") if isinstance(update.get("content"), dict) else {}
    text = content.get("text")
    if content.get("type") != "text" or not isinstance(text, str) or text == "":
        return None
    return text


def complete_assistant_text(protocol, event):
    """User-visible text of one finished assistant block, or None."""
    if not isinstance(event, dict):
        return None
    if protocol == CLAUDE_STREAM_JSON:
        return _claude_assistant_text(event)
    if protocol == CODEX_APP_SERVER:
        return _codex_assistant_text(event)
    return None


class Narration:
    """Hold executor prose until it is a complete chat unit.

    A Claude or Codex text block is complete. ACP chunks stay until a blank
    line closes a paragraph. The hold is not a message: what ``take`` does not
    return is dropped with the object.
    """

    def __init__(self):
        self.pending = ""
        self.pending_kind = None
        self.ready = []

    def feed(self, protocol, event):
        if protocol == ACP:
            chunk = acp_chunk_text(event)
            if chunk is None:
                return
            if self.pending_kind == "block":
                self._release_pending()
            self.pending_kind = "chunk"
            self.pending += chunk
            self._release_paragraphs()
            return
        if protocol not in (CLAUDE_STREAM_JSON, CODEX_APP_SERVER):
            return
        text = complete_assistant_text(protocol, event)
        if text is None:
            if self.pending_kind == "block":
                self._release_pending()
            return
        self._accept_block(text)

    def _accept_block(self, text):
        if (self.pending_kind == "block" and len(self.pending) <= _NARRATION_SHORT
                and len(text) <= _NARRATION_SHORT):
            merged = self.pending
            if not merged.endswith("\n") and not text.startswith("\n"):
                merged += "\n"
            merged += text
            if len(merged.encode("utf-8")) <= NARRATION_TEXT_LIMIT:
                self.pending = merged
                return
        if self.pending_kind == "block":
            self._release_pending()
        if len(text) <= _NARRATION_SHORT:
            self.pending = text
            self.pending_kind = "block"
            return
        self._emit(text)

    def _release_paragraphs(self):
        while "\n\n" in self.pending:
            head, self.pending = self.pending.split("\n\n", 1)
            self._emit(head)
        if not self.pending:
            self.pending_kind = None

    def _release_pending(self):
        text = self.pending
        self.pending = ""
        self.pending_kind = None
        self._emit(text)

    def _emit(self, text):
        # Do not cut to the chat byte cap here. A secret that sits on that
        # cut is only visible to the redactor when the complete unit is fed
        # first; publish_executor_prose redacts, then splits.
        if not isinstance(text, str):
            return
        text = text.strip()
        if text:
            self.ready.append(text)

    def take(self):
        """Complete units ready to store. An open ACP paragraph stays held."""
        if self.pending_kind == "block":
            self._release_pending()
        ready, self.ready = self.ready, []
        return ready


def append_narration(directory, seq, text):
    """Append one redacted prose line. A symlink or a full file is left alone."""
    if type(seq) is not int or isinstance(seq, bool) or seq < 1:
        return False
    if not isinstance(text, str) or not text.strip():
        return False
    if len(text.encode("utf-8")) > NARRATION_TEXT_LIMIT:
        return False
    path = Path(directory) / NARRATION_FILE
    data = (json.dumps({"seq": seq, "text": text}, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        st = os.lstat(path)
    except OSError:
        st = None
    if st is not None:
        if not statmod.S_ISREG(st.st_mode) or st.st_size + len(data) > NARRATION_MAX_BYTES:
            return False
    flags = os.O_CREAT | os.O_APPEND | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(path), flags, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    return True


def read_narration(directory):
    """Redacted prose lines already written for this run. Malformed lines are skipped."""
    path = Path(directory) / NARRATION_FILE
    try:
        st = os.lstat(path)
    except OSError:
        return []
    if not statmod.S_ISREG(st.st_mode) or st.st_size > NARRATION_MAX_BYTES:
        return []
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    rows, seen = [], set()
    for line in raw.splitlines():
        event = _json_object(line)
        if not isinstance(event, dict):
            continue
        seq = event.get("seq")
        text = event.get("text")
        if type(seq) is not int or isinstance(seq, bool) or seq < 1 or seq in seen:
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        if len(text.encode("utf-8")) > NARRATION_TEXT_LIMIT:
            continue
        seen.add(seq)
        rows.append({"seq": seq, "text": text})
    rows.sort(key=lambda row: row["seq"])
    return rows


def publish_executor_prose(directory, narration, secrets, seq_box):
    """Write complete prose the hold has released. The open hold stays unwritten.

    Redact each released unit in full, then cut to the chat byte cap, so a
    secret that straddles that cap is still replaced.
    """
    try:
        for piece in narration.take():
            clean = redact_prose(piece, secrets)
            for part in split_prose(clean):
                seq_box[0] += 1
                append_narration(directory, seq_box[0], part)
    except OSError:
        return


def supervise(directory):
    # A later supervise() does not adopt this attempt: it does not spawn, and it
    # does not signal. The process that launched the executor owns the cancel
    # escalation through SIGKILL. A coordinator restart leaves that process
    # running; killing a recorded pgid from a new process is not safe (the id
    # can be reused once the leader is reaped).
    if any((directory / name).exists() for name in ("supervisor.json", "started.json", "receipt.json")):
        return # pre-claim runner upgrade: never take over an existing attempt
    # Durable, never-reclaimed fence: even a direct/repeated `run` cannot spawn
    # another side-effect process for this execution. A crashed owner requires
    # reconciliation, never an automatic takeover.
    try:
        with (directory / "supervisor.claim").open("x", encoding="utf-8") as claim:
            json.dump({"pid": os.getpid()}, claim)
            claim.flush()
            os.fsync(claim.fileno())
    except FileExistsError:
        return
    spec = json.loads((directory / "spec.json").read_text(encoding="utf-8"))
    execution_id = spec["execution_id"]
    attempt_uuid = spec.get("attempt_uuid")
    receipt = {"execution_id": execution_id, "spec_digest": spec["spec_digest"],
               "attempt_uuid": attempt_uuid, "started": time.time()}
    # Self-report supervisor identity EARLY (before the executor spawns): a
    # coordinator that lost the start response can still fence this attempt's
    # liveness and adopt it.
    write_json(directory / "supervisor.json",
               {"pid": os.getpid(), "execution_id": execution_id, "attempt_uuid": attempt_uuid})
    acquired, proc, job = [], None, None
    pgroup = False
    session = reader = stderr_reader = None
    stream_state, stream_lock = {}, threading.Lock()
    confirmed = True
    try:
        if spec.get("deadline_at") is not None and time.time() >= spec["deadline_at"]:
            raise ValueError("project_deadline_exceeded")
        # A pinned binary or guard that does not match its catalog digest never starts.
        _enforce_pinned_digests(spec)
        # Decide the supervision BEFORE any side effect (resource acquire, CLI
        # spawn). Re-detected here at spawn (never trust only the cached probe).
        # A tier that can never confirm its scope, or one weaker than the floor
        # frozen at submit, is refused outright: running first and reporting
        # unknown afterwards cannot undo what the CLI already wrote;
        # — no silent downgrade, e.g. cgroup -> process group).
        floor = spec.get("supervision_floor")
        # The group tier needs BOTH the host consent and a frozen floor: a spec
        # without a floor (older control side, previously task) was never routed on the
        # group tier, so falling back to it would be a silent downgrade.
        tier = _detect_supervision(spec.get("allow_pgroup_cooperative") is True and floor is not None)
        if floor is not None and floor not in SUPERVISION_RANK:
            raise ValueError("supervision_floor_invalid") # unknown != no floor
        if tier not in SUPERVISION_RANK or SUPERVISION_RANK[tier] < SUPERVISION_RANK.get(floor, 0):
            raise ValueError("supervision_unavailable:" + str(tier))
        roots = spec["allowed_roots"]
        check_control_separation(roots, spec.get("control_roots", [str(directory)]))
        cwd = checked(spec["cwd"], roots)
        for item in spec.get("inputs", []):
            if file_hash(checked(item["path"], roots)) != item["digest"]:
                raise ValueError("source_changed")
        for resource in spec.get("resources", []):
            if command(resource["acquire_argv"]):
                raise ValueError("resource_busy")
            acquired.append(resource)
            write_json(directory / "claims.json", {"execution_id": execution_id, "keys": [x["key"] for x in acquired]})
        # Dedicated output dir (primary harvest channel). Lives under the task
        # cwd so it stays inside allowed_roots — artifacts must be re-readable
        # via the same checked() boundary when the user later downloads them.
        # A per-execution subdir keeps concurrent tasks in the same cwd from
        # cross-attributing each other's output. Best-effort: a read-only cwd
        # (verified_read task) can't create it — we degrade to no output_dir
        # rather than fail an otherwise-valid run.
        output_dir = None
        try:
            candidate = execution_output_dir(cwd, execution_id)
            candidate.mkdir(parents=True, exist_ok=True)
            # Re-validate AFTER creation: reject if.xpp-out was pre-seeded as a
            # symlink/junction pointing out of (or elsewhere within) the roots,
            # which would otherwise let the executor write — and us harvest —
            # outside the intended per-execution sandbox.
            output_dir = checked(str(candidate), roots)
        except (ValueError, OSError, RuntimeError):
            output_dir = None
        #: argv/stdin carry the prompt, so bind the real output dir into it here —
        # after output_dir is known and before the executor is launched.
        prompt = bind_output_dir(spec["prompt"], output_dir)
        turn_text = prompt
        acted_interrupts, sent_uuids = set(), set()
        # cwd first-layer snapshot for the fallback: only files that appear
        # AFTER the run (and match a deliverable extension) get auto-collected,
        # so pre-existing source/input files are never treated as deliverables.
        # If the snapshot fails we DISABLE the fallback (cwd_before=None) rather
        # than treat every pre-existing media/doc file as newly produced.
        try:
            cwd_before = {p.name for p in cwd.iterdir()}
        except OSError:
            cwd_before = None
        env_keys = {"PATH", "HOME", "USERPROFILE", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "LANG", "LC_ALL"}
        env_keys.update(spec.get("env_allowlist", []))
        env = {key: value for key, value in os.environ.items()
               if key in env_keys and key not in {"PANGPANG_TOKEN", "XIAN_PANGPANG_TOKEN"}}
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        env.update({key: value for key, value in spec.get("extra_env", {}).items()
                    if not key.startswith(("PANGPANG_", "XIAN_PANGPANG_"))})
        # Set XPP_OUTPUT_DIR *after* extra_env so a stray same-named config entry
        # cannot redirect the executor away from the harvested output dir.
        if output_dir is not None:
            env["XPP_OUTPUT_DIR"] = str(output_dir)
        injected = []
        if spec.get("secret_refs"):
            from vault import Vault
            vault = Vault(spec["vault_path"])
            try:
                for name, ref in spec["secret_refs"].items():
                    value = vault.get(ref)
                    env[name] = value
                    injected.append(value)
            finally: vault.close()
        for connection in spec.get("knowledge_connections", []):
            env_key = connection.get("bearer_token_env")
            if env_key and not env.get(env_key):
                raise ValueError("knowledge_credential_unavailable")
            if env_key and env[env_key] not in injected:
                injected.append(env[env_key])
        if spec.get("knowledge_connections"):
            receipt["knowledge"] = {"status": "passed_to_native_required_mcp",
                "connection_ids": [c["id"] for c in spec["knowledge_connections"]],
                "content_isolation": "native_and_remote_service_permissions; not an OS sandbox"}
        if spec.get("lean_enabled"):
            lean = shutil.which("lean", path=env.get("PATH", ""))
            receipt["lean"] = {"selected": True, "availability": "unavailable", "proof_status": "not_assessed"}
            if lean:
                try:
                    checked_lean = subprocess.run([lean, "--version"], cwd=cwd, env=env,
                        capture_output=True, timeout=5, text=True, encoding="utf-8", errors="replace")
                    toolchain = checked_lean.stdout.strip()
                    for secret in injected:
                        toolchain = toolchain.replace(secret, "[redacted]")
                    receipt["lean"].update(availability="available" if checked_lean.returncode == 0 else "unavailable",
                                           toolchain=toolchain[:300])
                except (OSError, subprocess.TimeoutExpired):
                    receipt["lean"]["availability"] = "unconfirmed"
        truncated = [False]
        # Seq survives a resume relaunch so a later turn does not reuse line 1.
        narration_seq = [0]
        while True:
            continuing = (directory / SESSION_RESUME_MARK).is_file()
            if continuing and (directory / "job-assigned").exists():
                (directory / "job-assigned").unlink()
            # Captured before a cgroup wrapper replaces argv. The child inherits
            # this pipe and execs the same executor_argv, so the session still
            # speaks to the CLI.
            cli_argv = executor_argv(spec, turn_text, resume=continuing)
            session_protocol = stdin_session_protocol(spec, cli_argv)
            cli_argv, usage_protocol = opencode_usage_argv(cli_argv) if not session_protocol else (cli_argv, None)
            argv = list(cli_argv)
            scope_unit = None
            if os.name == "nt":
                from windows_job import Job
                job = Job()
                argv = [sys.executable, str(Path(__file__).resolve()), "child", str(directory)]
            elif tier == PGROUP_COOPERATIVE:
                # L0 process-group tier: start_new_session below makes the CLI the
                # leader of its own group; cleanup is _settle_process_group.
                pgroup = True
            elif tier == "linux-cgroup-cooperative":
                # L0 cooperative strong-ish containment: run the executor inside a
                # systemd --user transient scope so cgroup.kill can whole-tree-kill it.
                # The RuntimeMaxSec backstop reaps a leaked scope if BOTH runner and
                # coordinator vanish (a systemd scope, unlike a Windows Job, does not
                # die with its launcher).
                # The payload is the same gated child Windows already uses. It does not
                # exec the CLI until job-assigned exists, and that file is created only
                # after resolve() below. A short command therefore cannot exit — and
                # --collect cannot drop the unit — before the scope cgroup is known.
                from linux_job import LinuxJob, scope_argv
                scope_unit = "xpp-" + execution_id
                backstop = int(spec.get("timeout_s", 3600)) + 300
                argv = scope_argv(scope_unit, runtime_max_sec=backstop) + [
                    sys.executable, str(Path(__file__).resolve()), "child", str(directory)]
                job = LinuxJob(scope_unit)
                # `systemd-run --user` must reach the caller's user bus to register the
                # scope. Those vars are NOT in the executor env allowlist above, so add
                # them for the wrapped launch. Under --scope the executor shares this
                # env, but XDG_RUNTIME_DIR is not a security boundary (a same-UID process
                # can construct /run/user/$UID/bus itself) and in L0 the executor is
                # already trusted — so this is not an isolation regression.
                for _bus in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
                    if os.environ.get(_bus):
                        env[_bus] = os.environ[_bus]
            stream_state = {"result_text": None, "confirmed": set()}
            stream_lock = threading.Lock()
            stop_session = threading.Event()
            session = None
            reader = None
            stderr_reader = None
            # An open-stdin protocol keeps stderr off the stdout parser. Other
            # executors stay on the merged pipe they already had.
            proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE if session_protocol else subprocess.STDOUT,
                                    start_new_session=os.name != "nt", env=env)
            confirmed = False
            if job:
                job.assign(proc)
                # Windows: AssignProcessToJobObject has already contained this pid, so
                # the child may launch the CLI now. Linux assign() does not contain
                # anything; touching here would release the CLI before the scope exists.
                if scope_unit is None:
                    (directory / "job-assigned").touch()
            # Ready gate: the child is waiting. Resolve the scope's real cgroup path
            # before releasing it to exec the CLI. If resolution fails, kill the
            # launched process group and fail closed. Do not start the CLI, and do
            # not fall through to a process group.
            if scope_unit is not None and not job.resolve():
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, OSError):
                    pass
                raise ValueError("cgroup_scope_unresolved:" + str(getattr(job, "resolve_error", None)))
            if scope_unit is not None:
                (directory / "job-assigned").touch()
            started = dict(receipt, launcher_pid=proc.pid)
            if scope_unit is not None:
                started.update(supervision="linux-cgroup-cooperative", unit=job.unit,
                               control_group=str(job.cgroup))
            else:
                started.update(pid=proc.pid, pgid=proc.pid, started_at=process_started_at(proc.pid))
                if pgroup:
                    started["supervision"] = PGROUP_COOPERATIVE
            write_json(directory / "started.json", started)
            log_lock = threading.Lock()
            def drain(stream, parse):
                total = 0
                pending = b""
                narration = Narration()
                redactor = _load_redactor()(injected) if injected else None
                def fold(lines):
                    if not lines:
                        return
                    with stream_lock:
                        for line in lines:
                            event = _json_object(line)
                            if event is None:
                                continue
                            if usage_protocol == "opencode-json":
                                apply_opencode_usage(stream_state, event)
                            else:
                                apply_stdin_event(session_protocol, stream_state, event)
                                narration.feed(session_protocol, event)
                    # Disk write stays outside the session lock. An open ACP
                    # paragraph is not in take(), so a cancel drops it.
                    publish_executor_prose(directory, narration, injected, narration_seq)
                with open(directory / "output.log", "ab") as out:
                    while True:
                        # read1, not read(n). A non-interactive pipe's read(n) keeps
                        # issuing raw reads until n bytes or EOF, so a JSON-RPC
                        # handshake shorter than n never reaches the session while
                        # the process is alive. read1 returns one raw read.
                        block = stream.read1(4096) if hasattr(stream, "read1") else stream.read(4096)
                        finished = not block
                        if parse and block:
                            pending, lines = _consume_stream_lines(pending, block, final=False)
                            fold(lines)
                        logged = redactor.feed(block, final=finished) if redactor else block
                        left = max(0, spec.get("log_bytes", 4 * 1024 * 1024) - total)
                        with log_lock:
                            out.write(logged[:left])
                            out.flush()
                        total += len(logged)
                        truncated[0] |= len(logged) > left
                        if finished:
                            if parse and pending:
                                _, lines = _consume_stream_lines(pending, b"", final=True)
                                fold(lines)
                            break
            reader = threading.Thread(target=drain, args=(proc.stdout, bool(session_protocol or usage_protocol)), daemon=True)
            reader.start()
            stderr_reader = None
            if session_protocol and proc.stderr is not None:
                stderr_reader = threading.Thread(target=drain, args=(proc.stderr, False), daemon=True)
                stderr_reader.start()
            if session_protocol:
                target = _open_stdin_session(session_protocol)
                session = threading.Thread(
                    target=target,
                    args=(proc, directory, spec, prompt, stream_state, stream_lock, stop_session),
                    daemon=True)
                session.start()
            else:
                def feed(text=turn_text, resume_turn=continuing, process=proc):
                    try:
                        if spec.get("prompt_mode", "stdin") == "stdin" or resume_turn:
                            process.stdin.write(text.encode())
                        process.stdin.close()
                    except (BrokenPipeError, OSError):
                        pass
                threading.Thread(target=feed, daemon=True).start()
            pending_ids, pending_rows = None, None
            resume_signal_sent = False
            cancelled, timed_out = False, False
            # The group tier must not reap the leader before the group is killed.
            exited = _exit_watcher(proc.pid) if pgroup else (lambda: proc.poll() is not None)
            # Latched on the first look at the cancel file. A second cancel does not
            # move cancel_at or send a signal that was already sent.
            cancel_at = None
            sigint_sent = False
            sigterm_sent = False
            term_at = None
            while not exited():
                if (directory / "cancel").exists():
                    cancelled = True
                timed_out = (time.time() - receipt["started"] > spec.get("timeout_s", 3600)
                             or (spec.get("deadline_at") is not None and time.time() >= spec["deadline_at"]))
                # POSIX cancel: SIGINT, then SIGTERM, then the existing hard kill
                # below this loop. Windows has no CREATE_NEW_PROCESS_GROUP on the
                # child, so CTRL_BREAK_EVENT has no group to land on; cancel there
                # keeps the immediate Job Object termination. A timeout is not a
                # cancel: it still stops immediately, and it preempts a grace window.
                if cancelled and os.name != "nt" and not timed_out:
                    now = time.monotonic()
                    if cancel_at is None:
                        cancel_at = now
                    if not sigint_sent:
                        _signal_group(proc.pid, signal.SIGINT)
                        sigint_sent = True
                    elif not sigterm_sent and now - cancel_at >= CANCEL_GRACE_S:
                        _signal_group(proc.pid, signal.SIGTERM)
                        sigterm_sent = True
                        term_at = now
                    elif sigterm_sent and term_at is not None and now - term_at >= CANCEL_TERM_WAIT_S:
                        break
                    time.sleep(.05)
                    continue
                if cancelled or timed_out:
                    if job:
                        job.terminate()
                    else:
                        os.killpg(proc.pid, signal.SIGTERM)
                    if pgroup:
                        # Bounded grace; _settle_process_group force-kills whatever is left.
                        deadline = time.time() + CANCEL_TERM_WAIT_S
                        while not exited() and time.time() < deadline:
                            time.sleep(.05)
                        break
                    try:
                        proc.wait(CANCEL_TERM_WAIT_S)
                    except subprocess.TimeoutExpired:
                        if job:
                            job.terminate()
                        else:
                            os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(5)
                    break
                if (spec.get("resume_protocol") == CLI_SESSION_RESUME
                        and os.name != "nt" and not resume_signal_sent):
                    found = resume_continuation(directory, acted_interrupts, sent_uuids)
                    if found and found[1]:
                        _signal_group(proc.pid, signal.SIGINT)
                        resume_signal_sent = True
                        pending_ids, pending_rows = found
                time.sleep(.1)
            # Tier 2: the turn stopped and a sentence is waiting. Reap this
            # process, then launch `--resume` of the same derived session id.
            # Cancel and timeout do not resume. No resume protocol: one turn.
            resume_rows = None
            if (spec.get("resume_protocol") == CLI_SESSION_RESUME
                    and os.name != "nt" and not cancelled and not timed_out):
                if not pending_rows:
                    found = resume_continuation(directory, acted_interrupts, sent_uuids)
                    if found and found[1]:
                        pending_ids, pending_rows = found
                if pending_rows:
                    resume_rows = (pending_ids, pending_rows)
            if resume_rows is None:
                break
            stop_session.set()
            if session is not None:
                session.join(2)
            if reader is not None:
                reader.join(2)
            if stderr_reader is not None:
                stderr_reader.join(2)
            if pgroup:
                if not _settle_process_group(proc, []):
                    raise ValueError("process_tree_unverified")
            else:
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    raise ValueError("resume_leader_wait_timeout")
                if job is not None:
                    job.close()
                    job = None
            for stream in (proc.stdout, proc.stderr, proc.stdin):
                if stream is not None and not stream.closed:
                    try:
                        stream.close()
                    except OSError:
                        pass
            ids, rows = resume_rows
            for key in ids:
                acted_interrupts.add(key)
            turn_text = "\n".join(row["text"] for row in rows)
            for row in rows:
                sent_uuids.add(row["uuid"])
            mark_session_resume(directory)
            confirmed = False
        # A CLI may exit leaving tool children behind. Terminate and verify the
        # group before writing a terminal receipt or releasing a shared slot.
        alive = job.alive if job else lambda: group_alive(proc.pid)
        settle_why = []
        if pgroup:
            confirmed = _settle_process_group(proc, settle_why)
        elif alive():
            if job:
                job.terminate()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        for _ in range(0 if pgroup else 30):
            if not alive():
                # A Windows Job Object (KILL_ON_JOB_CLOSE) contains ALL descendants,
                # so an empty job is a true tree-termination fact. A Linux systemd
                # scope with cgroup.kill is equivalent: a child that called setsid()
                # escaped the process group but NOT the cgroup, so an empty cgroup
                # (populated 0) proves the scope's subtree is empty (L0: not against a
                # same-UID payload that migrates itself out). A bare POSIX process
                # group is NEITHER: setsid escapes it, so an empty group proves
                # nothing about escaped descendants. A bare group is refused before
                # launch; only the consented L0 group tier (settled above) confirms,
                # and only its own group scope.
                if job:
                    confirmed = True
                break
            time.sleep(.1)
        stop_session.set()
        if session is not None:
            session.join(2)
        reader.join(2)
        if stderr_reader is not None:
            stderr_reader.join(2)
        if not confirmed:
            raise ValueError("process_tree_unverified" + "".join(":" + w for w in settle_why))
        artifacts, output_warnings = [], []
        skipped = {}

        def note_oversize(path, size):
            # Keep existing contract warnings first. Never copy a directory,
            # control character or injected credential into this explanation.
            if len(skipped) >= 20 or path in skipped:
                return
            name = redact_prose(path.name, injected) if path.name.isprintable() else "[redacted]"
            if not name.isprintable() or any(c in name for c in "/\\:"):
                name = "[redacted]"
            skipped[path] = {"issue": "artifact_too_large", "output": name[:120],
                             "size": size, "limit": HARVEST_MAX_FILE_BYTES}

        budget = {"files": HARVEST_MAX_FILES, "bytes": HARVEST_MAX_TOTAL_BYTES}
        seen_digests = set()
        # Chat names. Lexical form, so `sub/./a.md` and the file `sub/a.md` agree.
        # Required paths are recorded before the broad walk: a same-bytes sibling
        # must not keep the only digest slot.
        contract = set()
        for raw in list(spec.get("required_outputs") or []) + list(spec.get("outputs") or []):
            named = contract_rel(str(raw))
            if named:
                contract.add(named)
        if output_dir is not None:
            for raw in spec.get("required_outputs") or []:
                if not contract_rel(str(raw)):
                    continue
                try:
                    found = checked(str(Path(output_dir) / str(raw)), roots, False)
                    # Same boundary as verify_required_outputs. allowed_roots is
                    # not enough: a symlink may resolve to another root.
                    if not found.is_file() or not _inside(found, output_dir):
                        continue
                    art = _harvest_one(found, roots, oversize=note_oversize)
                    if not art or not _inside(art["path"], output_dir):
                        continue
                    # In-boundary alias: the contract name is the chat item.
                    # Path identity still decides digest ties, so a real
                    # report.md is not dropped for a same-bytes symlink.
                    _note_harvested(artifacts, seen_digests, budget, art, source="output_dir",
                                    rel=contract_rel(str(raw)), contract=contract,
                                    output_dir=output_dir, cwd=cwd)
                except (ValueError, OSError, RuntimeError):
                    continue
        # (1) Declared outputs. `outputs` is the declared file list. This loop
        # NEVER overwrites receipt.status (the process/native reduction below owns
        # it). A relative
        # entry is satisfied by output_dir/<raw> first — the directory the
        # delivery prompt tells the executor to write — and then by cwd/<raw>.
        # A stale cwd file must not bind the declaration ahead of the fresh
        # output-dir file. declared_output_missing is recorded only when
        # neither place has the file. No other directory is consulted. No
        # freshness check: a file that is present is enough. A hit is harvested
        # here; the output_dir pass below shares seen_digests, so the same
        # bytes are not registered twice. The declared name is the identity even
        # when the resolved file sits in another allowed root. Service.complete_task
        # reads the declared_output_missing subset when it adjudicates business success.
        for raw in spec.get("outputs", []):
            try:
                places = []
                if output_dir is not None and not os.path.isabs(str(raw)):
                    places.append(str(Path(output_dir) / str(raw)))
                places.append(str(raw) if os.path.isabs(str(raw)) else str(Path(cwd) / str(raw)))
                found = None
                for candidate in places:
                    p = checked(candidate, roots, False)
                    if p.is_file():
                        found = p
                        break
                if found is None:
                    output_warnings.append({"output": str(raw)[:200], "issue": "declared_output_missing"})
                else:
                    art = _harvest_one(found, roots, oversize=note_oversize)
                    if not art:
                        continue
                    # Inside the boundary, the declared name is the chat item
                    # even when a symlink resolves to another relative path.
                    # Outside both roots, the name is all we can carry.
                    named = contract_rel(str(raw))
                    inside = _inside(art["path"], output_dir) or _inside(art["path"], cwd)
                    rel = named if (inside and named) else (
                        _rel_under(art["path"], output_dir) or _rel_under(art["path"], cwd) or named)
                    if rel is None:
                        output_warnings.append({"output": str(raw)[:200], "issue": "declared_output_unscoped"})
                    _note_harvested(artifacts, seen_digests, budget, art, source="declared",
                                    rel=rel, contract=contract, output_dir=output_dir, cwd=cwd)
            except (ValueError, OSError, RuntimeError) as error:
                # Any per-item failure — bad label, out-of-root, symlink loop, a file
                # that vanished between is_file() and hash/stat — stays a warning of
                # its exception type. It must not escape to the outer handler, and it
                # is not declared_output_missing (that issue is the only outputs
                # warning the control plane treats as a business failure).
                output_warnings.append({"output": str(raw)[:200], "issue": type(error).__name__ + ":" + str(error)[:120]})
        # (2) Dedicated output dir — the primary channel. Full recursive harvest
        # is recorded on this receipt and archived for evidence. No extension
        # filter: a file written under $XPP_OUTPUT_DIR stays in the evidence set.
        # Downloadable chat refs are chosen later, and only the hard contract
        # plus declared outputs are registered when required_outputs is set.
        # A contract path wins its digest slot over a same-bytes sibling.
        # harvest_dir still does not walk toolchain trees (.venv*, venv,
        # site-packages, __pycache__, *.dist-info, *.egg-info) or accept *.pyc /
        # pyvenv.cfg / Activate*, so a venv created for isolation cannot fill
        # the file budget.
        # Skipped if the dir could not be created/validated (read-only cwd, or
        # a rejected symlink seed).
        if output_dir is not None:
            harvest_dir(output_dir, roots, oversize=note_oversize, recursive=True, source="output_dir",
                        budget=budget, seen_digests=seen_digests, contract=contract,
                        into=artifacts, output_dir=output_dir, cwd=cwd)
        # (3) cwd shallow fallback — catches undeclared files (chart.png) written
        # straight to cwd. Only NEW first-layer files with a deliverable
        # extension qualify, so pre-existing source/input files are never
        # collected and a modified-in-place file is not treated as a deliverable.
        # Disabled entirely when the pre-run snapshot failed (cwd_before is None),
        # so we never mistake the whole pre-existing tree for new output.
        if cwd_before is not None:
            harvest_dir(cwd, roots, oversize=note_oversize, recursive=False, source="cwd_fallback",
                        budget=budget, seen_digests=seen_digests,
                        new_only_names=cwd_before, exts=HARVEST_FALLBACK_EXTS,
                        contract=contract, into=artifacts, output_dir=output_dir, cwd=cwd)
        # (4) Required outputs — the HARD deliverable contract (distinct from the
        # soft `outputs` hint above, which NEVER gates). Evidence only; never flips
        # receipt.status (raw execution fact is reduced from process exit, timeout,
        # control-plane cancel, and the current native outcome of Codex app-server
        # or Claude stream-json). The control plane (Service.complete_task)
        # adjudicates business success.
        required_results = verify_required_outputs(spec.get("required_outputs", []), output_dir, roots)
        archive_artifacts(directory, artifacts, roots, execution_id)
        native_outcome = None
        if session_protocol == ACP:
            # Not an interjection. The pending list is the hook's record
            # (acp_leave_pending): requests that were not answered.
            with stream_lock:
                result_text = stream_state.get("result_text")
                pending = list(stream_state.get("acp_pending") or ())
                acp_session_id = stream_state.get("acp_session_id")
                stop_reason = stream_state.get("stop_reason")
                decisions = list(stream_state.get("permission_decisions") or ())
            if injected and isinstance(result_text, str):
                for secret in injected:
                    result_text = result_text.replace(secret, "[redacted]")
            receipt["session_protocol"] = ACP
            if isinstance(acp_session_id, str) and acp_session_id:
                receipt["acp_session_id"] = acp_session_id
            if isinstance(stop_reason, str) and stop_reason:
                receipt["acp_stop_reason"] = stop_reason
            # A prompt whose result was actually written is not still pending.
            # An unanswered one stays on acp_pending and is not a decision.
            if decisions:
                answered_ids = {str(item.get("request_id")) for item in decisions}
                pending = [item for item in pending if str(item.get("id")) not in answered_ids]
                receipt["permission_decisions"] = decisions
            if pending:
                receipt["acp_pending"] = pending
            if isinstance(result_text, str):
                receipt["result_text"] = result_text[-65536:]
        elif usage_protocol == "opencode-json":
            with stream_lock:
                result_text = stream_state.get("result_text")
            if isinstance(result_text, str):
                for secret in injected:
                    result_text = result_text.replace(secret, "[redacted]")
                receipt["result_text"] = result_text[-65536:]
        elif session is not None:
            with stream_lock:
                confirmed_ids = set(stream_state["confirmed"])
                result_text = stream_state.get("result_text")
                if session_protocol in (CODEX_APP_SERVER, CLAUDE_STREAM_JSON):
                    # Snapshot under the same lock the reader folds events with.
                    # This is a supplementary execution fact, not a new entity.
                    outcome = stream_state.get("native_outcome")
                    if isinstance(outcome, dict):
                        native_outcome = dict(outcome)
            if injected and isinstance(result_text, str):
                for secret in injected:
                    result_text = result_text.replace(secret, "[redacted]")
            steer_rows = [row for row in read_steer_mailbox(directory)
                          if row.get("op") == "user" and isinstance(row.get("uuid"), str)]
            # Same fact the catalog declared. A stream-json launch without
            # tier 1 (a custom wrapper) must not grow an inject capability here.
            if spec.get("interjection_tier") == 1:
                receipt["interjection_tier"] = 1
            receipt["injects"] = [{"uuid": row["uuid"], "delivered": row["uuid"] in confirmed_ids}
                                  for row in steer_rows]
            if isinstance(result_text, str):
                receipt["result_text"] = result_text[-65536:]
        elif spec.get("resume_protocol") == CLI_SESSION_RESUME:
            # Not an online inject. `resumed` means the sentence was the stdin
            # of a later `--resume` of the derived session id. No delivery ack.
            steer_rows = [row for row in read_steer_mailbox(directory)
                          if row.get("op") == "user" and isinstance(row.get("uuid"), str)]
            receipt["interjection_tier"] = 2
            receipt["session_id"] = session_id_from_execution(execution_id)
            receipt["resumed"] = [{"uuid": row["uuid"], "resumed": row["uuid"] in sent_uuids}
                                  for row in steer_rows]
        # Reduce the raw execution fact. Priority is unchanged for the
        # higher-level causes: control-plane cancel, then timeout or a non-zero
        # process exit. Only then does the current protocol native outcome count
        # (Codex turn or Claude result): failed with exit 0 is still failed. An
        # unknown or absent native outcome leaves the legacy process-only path.
        # `exit_code` always keeps the real process value. The finally block's
        # cleanup proof may still override this with unknown; a native failure is
        # not a stop proof.
        native_status = native_outcome.get("status") if native_outcome else None
        native_failed = native_status in ("failed", "interrupted")
        if cancelled:
            status = "cancelled"
        elif timed_out or proc.returncode:
            status = "failed"
        elif native_failed:
            status = "failed"
        else:
            status = "succeeded"
        receipt.update(status=status, exit_code=proc.returncode, artifacts=artifacts,
                       output_warnings=(output_warnings + list(skipped.values()))[:20],
                       required_output_results=required_results,
                       truncated=truncated[0], timed_out=timed_out)
        if native_outcome is not None:
            receipt["native_outcome"] = native_outcome
        if native_failed and status == "failed" and not (timed_out or proc.returncode):
            # Fixed short code only, built by the protocol fold. Provider free
            # text stays in the operator log. Codex's two codes are unchanged.
            receipt["error"] = native_outcome.get("error")
    except Exception as error:
        # Avoid propagating command output or credentials into diagnostic data.
        receipt.update(status="failed" if confirmed else "unknown", error=type(error).__name__ + ":" + str(error)[:200])
    finally:
        # Close only streams no thread is blocked in. close() takes the same
        # buffer lock as read()/write(); a setsid child that inherited the
        # pipe keeps read() parked, and closing from here would deadlock
        # before the receipt is durable. Process exit still drops the fd.
        if proc is not None:
            idle_streams = []
            if reader is None or not reader.is_alive():
                idle_streams.append(proc.stdout)
            if stderr_reader is None or not stderr_reader.is_alive():
                idle_streams.append(proc.stderr)
            if session is None or not session.is_alive():
                idle_streams.append(proc.stdin)
            for stream in idle_streams:
                if stream is not None and not stream.closed:
                    try:
                        stream.close()
                    except OSError:
                        pass
        if job:
            job.close()
        if pgroup and proc is not None and proc.returncode is None:
            # Error path after launch: the leader is not reaped, so the pgid is
            # still ours. Best-effort stop; the run stays unknown regardless.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        if confirmed:
            for resource in reversed(acquired):
                try:
                    if command(resource["release_argv"]):
                        confirmed = False
                except Exception:
                    confirmed = False
        # process_tree_confirmed = "this attempt may release its claims and commit
        # its terminal state". Its SOURCE is read from the other fields: here, a
        # runner cleanup proof (`supervision` + `termination_evidence`) or an
        # explicit `not_launched`; elsewhere operator_resolution. Never "every
        # descendant ended".
        receipt.update(ended=time.time(), process_tree_confirmed=confirmed,
                       supervision=_receipt_supervision(job, pgroup))
        if proc is None:
            # The CLI was never spawned: nothing to terminate (explicit, never
            # inferred from a missing field).
            receipt["not_launched"] = "runner_prelaunch"
        if job is not None and getattr(job, "cgroup", None) is not None and confirmed:
            # L0 contract: populated 0 after cgroup.kill proves the scope's cgroup
            # subtree is empty. Record HOW it was proven so a reader never mistakes
            # this for adversarial (L1/L2) isolation.
            receipt["termination_evidence"] = "cgroup-v2-populated-zero"
        if pgroup and proc is not None and confirmed:
            # Only the CLI's own process group is proven empty; an escaped
            # descendant may still run and write.
            receipt["termination_evidence"] = "pgroup-empty"
        if not confirmed:
            receipt["status"] = "unknown"
        with stream_lock:
            receipt.update(usage_receipt(stream_state, finalized=reader is not None and not reader.is_alive()))
        write_json(directory / "receipt.json", receipt)


def read_json_bounded(path, limit=RECEIPT_MAX_BYTES):
    """Read a small JSON object file with regular-file + size guards. Never
    raises: a failed observation must look like 'no fact', not crash the
    observer. Symlinks are refused (read hardening)."""
    try:
        st = os.lstat(str(path))
    except OSError:
        return None
    if not statmod.S_ISREG(st.st_mode) or st.st_size > limit:
        return None
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            return None
        value = json.loads(raw)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_tail_bounded(path, n=16384):
    """Bounded tail read (O(1) seek; never the whole growing log)."""
    try:
        st = os.lstat(str(path))
    except OSError:
        return None
    if not statmod.S_ISREG(st.st_mode):
        return None
    try:
        with open(path, "rb") as f:
            f.seek(max(0, st.st_size - n))
            return f.read(n).decode("utf-8", errors="replace")
    except OSError:
        return None


def inspect(directory, *, include_tail=False):
    """Pure, side-effect-free observation of a run directory. Called
    in-process for local transports — no subprocess spawn per poll.

    Returns a receipt-shaped dict. No receipt on disk is reported as
    {'status': 'unknown'} WITHOUT identity fields: that is the observation
    ABSENCE state, not a runner verdict, and callers must never treat a bare
    'unknown' as a fact. A runner-written receipt always carries
    execution_id + spec_digest (and, for new attempts, attempt_uuid)."""
    result = {"status": "unknown"}
    receipt = read_json_bounded(str(directory / "receipt.json"))
    if receipt is not None:
        status = receipt.get("status")
        if (isinstance(status, str) and status in {"succeeded", "failed", "cancelled", "unknown"}
                and isinstance(receipt.get("execution_id"), str)
                and isinstance(receipt.get("spec_digest"), str)):
            result.update(receipt)
    if include_tail:
        # An open-stdin attempt stores its final text on the receipt. The raw
        # event log is not that result.
        extracted = result.get("result_text")
        if isinstance(extracted, str):
            result["tail"] = extracted
        else:
            tail = read_tail_bounded(str(directory / "output.log"))
            if tail is not None:
                result["tail"] = tail
    return result


def _stdin_json():
    """Read a JSON payload from stdin as UTF-8, independent of the process locale.
    execution._run sends UTF-8 bytes (execution.py); decoding stdin with the system
    codec instead (cp936/GBK on a Chinese Windows host) corrupts non-ASCII payloads
    into surrogates and crashes downstream (e.g. an inject's text.encode()), which
    surfaces as runner_rejected_request with no mailbox file written."""
    return json.loads(sys.stdin.buffer.read().decode("utf-8"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["run", "start", "child", "inspect", "cancel", "inject", "probe", "hash", "read", "write",
                                           "receive", "list", "artifact_read"])
    parser.add_argument("directory", nargs="?")
    args = parser.parse_args()
    if args.action == "artifact_read":
        spec = _stdin_json()
        sha = spec.get("digest", "")
        if not re.fullmatch(r"[a-f0-9]{64}", sha):
            raise ValueError("invalid_artifact_digest")
        directory = Path(args.directory).resolve()
        path = checked(str(directory / "artifacts" / sha), [str(directory)])
        result = read_file_bytes(path)
        if result["digest"] != sha:
            raise ValueError("snapshot_digest_mismatch")
    elif args.action in {"probe", "hash", "read", "write", "receive", "list"}:
        spec = _stdin_json()
        if args.action == "probe":
            result = probe(spec)
        elif args.action == "receive":
            result = receive_file(spec)
        elif args.action == "list":
            result = list_dir(spec)
        else:
            p = checked(spec["path"], spec["allowed_roots"], args.action != "write")
            if args.action == "write":
                # Exclusive create only. Never overwrite a user's working file.
                data = base64.b64decode(spec["data"], validate=True)
                with open(p, "xb") as out:
                    out.write(data)
                result = {"path": str(p), "digest": file_hash(p)}
            elif args.action == "hash":
                result = {"path": str(p), "digest": file_hash(p), "size": p.stat().st_size}
            else:
                result = read_file_bytes(p)
    else:
        directory = Path(args.directory).resolve()
        if args.action == "child":
            # Outlast LinuxJob.resolve. Its budget is 5s, and one systemctl
            # call inside that loop uses timeout=10, so resolve can return
            # after this process has already started. Exiting 125 first makes
            # the receipt report a CLI that never ran.
            deadline = time.monotonic() + 5.0 + 10
            while True:
                if (directory / "job-assigned").exists():
                    spec = json.loads((directory / "spec.json").read_text(encoding="utf-8"))
                    # Launched with the supervisor's env, so the bound dir is available
                    # here too — the child must not hand the CLI a raw $XPP_OUTPUT_DIR.
                    bound = bind_output_dir(spec["prompt"], os.environ.get("XPP_OUTPUT_DIR"))
                    argv = executor_argv(
                        spec, bound, resume=(directory / SESSION_RESUME_MARK).is_file())
                    # Inherit cwd: supervise() launched this child with
                    # cwd=checked(spec["cwd"]). The raw spec value may be
                    # unexpanded (~) or re-resolve differently by now.
                    sys.exit(subprocess.call(argv))
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(.1, remaining))
            sys.exit(125)
        if args.action == "run":
            supervise(directory)
            return
        if args.action == "start":
            # The claim is durable BEFORE Popen. Losing the ACK or dying between
            # claim and spawn cannot cause a second launch on retry.
            try:
                with (directory / "start.claim").open("x", encoding="utf-8") as claim:
                    json.dump({"claimed_at": time.time()}, claim)
                    claim.flush()
                    os.fsync(claim.fileno())
            except FileExistsError:
                result = read_json_bounded(directory / "start.json") or {"status": "starting"}
            else:
                # Upgrade fence: pre-claim runners may already exist. Any legacy
                # launch evidence forbids creating a second supervisor as well.
                legacy = read_json_bounded(directory / "supervisor.json")
                if legacy or any((directory / name).exists() for name in ("started.json", "receipt.json", "supervisor.claim")):
                    result = {"status": "starting"}
                else:
                    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "run", str(directory)],
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            start_new_session=os.name != "nt")
                    result = {"supervisor_pid": proc.pid}
                with (directory / "start.json").open("x", encoding="utf-8") as ack:
                    json.dump(result, ack)
                    ack.flush()
                    os.fsync(ack.fileno())
        elif args.action == "cancel":
            request_cancel(directory)
            result = {"status": "cancel_requested"}
        elif args.action == "inject":
            result = accept_inject(directory, _stdin_json())
        else:
            # Remote (SSH) inspect keeps the legacy always-tail behaviour: the
            # 16KB tail transfer is part of the remote RPC contract. Local
            # transports call inspect() in-process with tail only at settle.
            result = inspect(directory, include_tail=True)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
