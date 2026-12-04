"""Operator-requested batch upgrades through the existing device upgrade path."""
from .store import Fault, assert_no_txn_io


def batch_upgrade(service, body):
    assert_no_txn_io("batch_device_upgrade")
    if not service.broker.upgrade_batch_lock.acquire(blocking=False):
        raise Fault("device_upgrade_in_progress", 409)
    try:
        return _batch_upgrade(service, body)
    finally:
        service.broker.upgrade_batch_lock.release()


def _batch_upgrade(service, body):
    from .install_git import install_identity, require_target_commit, require_tracking_ancestor

    assert_no_txn_io("batch_device_upgrade")
    target = require_target_commit(install_identity().get("commit"))
    # A stale confirmation must not silently choose a different cloud version.
    if (body or {}).get("target_commit") != target:
        raise Fault("cloud_upgrade_target_changed", 409)
    results = []
    tracking_checked = False
    tracking_error = None
    devices = {d["id"]: d for d in service.broker.devices()}
    for host in list(service.execution.hosts.values()):
        device = devices.get(host["id"], {})
        if (host.get("transport") != "connector" or device.get("revoked")
                or device.get("online") is not True or device.get("source") != "git"
                or str(device.get("commit", "")).lower() == target):
            continue
        row = {"host_id": host["id"], "name": host.get("name") or host["id"]}
        # A late result must not cause a second upgrade to be enqueued.
        if device.get("upgrade_pending"):
            results.append(dict(row, status="unconfirmed", code="connector_operation_pending"))
            continue
        try:
            # Cloud tracking is the same for this frozen target across the batch.
            # Cache its result (including a fault), not per-device prerequisites.
            if not tracking_checked:
                try:
                    require_tracking_ancestor(target)
                except Fault as error:
                    tracking_error = error
                tracking_checked = True
            if tracking_error:
                raise tracking_error
            result = service.device_upgrade(host["id"], {"target_commit": target}, _tracking_checked=target)
            status = ("updated" if result.get("restarting") or result.get("status") == "updated"
                      else "already_current" if result.get("status") == "already_current"
                      else "unconfirmed")
            results.append(dict(row, status=status, restarting=result.get("restarting") is True))
        except Fault as error:
            status = ("unconfirmed" if error.code == "connector_operation_pending"
                      else "blocked" if error.code == "upgrade_blocked_active_runs"
                      else "skipped" if error.code in {"connector_offline", "device_revoked",
                                                       "install_not_git_checkout", "upgrade_requires_connector"}
                      else "failed")
            results.append(dict(row, status=status, code=error.code))
        except Exception:
            results.append(dict(row, status="failed", code="device_upgrade_failed"))
    return {"target_commit": target, "results": results}
