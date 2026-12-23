"""Ordinary pose copies from the optional 18141 receiver, never formal packages."""

import json
import sqlite3
import time

from .poses import check_name


class ExpiredPreview(ValueError):
    """An authenticated receipt is past its validity window."""


def enabled(receiver):
    return getattr(getattr(receiver, "pose_library", None), "enabled", False) is True


def _source(receiver, record, sequence_id):
    # Use the receiver's own trust store and validator. Both receiver 1.4 and 1.5
    # persist received-pose-sequence/1, but their UI and catalog fields differ.
    from remote_execution import inspection
    from remote_execution.contract import verified

    envelope = receiver.inspection.get(record["package_id"])
    packet = verified(envelope, receiver.keys)
    if (
        record["schema"] != "received-pose-sequence/1"
        or record["source_preview_only"] is not True
        or record["package_id"] != packet["package_id"]
        or record["label"] != packet["label"]
        or sequence_id != record["sha256"]
        or sequence_id != envelope["sha256"]
    ):
        raise ValueError("接收记录与原包不一致")
    if time.time() >= packet["expires_at"]:
        raise ExpiredPreview("预览包已过期，请在 18141 重新发送。")
    inspection.validate(packet, receiver.config["recipient"])
    axes = packet["joint_names"]
    fixed = record["fixed_axis_snapshot"]
    units = {j["name"]: j["unit"] for j in record["observed_pose_identity"]["joints"]}
    if (
        set(fixed) != set(units) - set(axes)
        or any(units[n] != "m" for n in fixed)
        or [units[n] for n in axes] != packet["units"]["position"]
    ):
        raise ValueError("实验零位的固定轴或单位不一致")
    targets = record["expected_poses"]
    if set(targets) != {check_name(s["name"]) for s in record["steps"]}:
        raise ValueError("位姿清单与动作段不一致")
    for step, original in zip(record["steps"], packet["steps"], strict=True):
        target = dict(zip(axes, original["target"], strict=True)) | fixed
        if (
            targets[step["name"]] != target
            or step["gear"] != original["gear"]
            or step["dwell_s"] != original["dwell_s"]
        ):
            raise ValueError("位姿、档位或停留已变化")
    return dict(zip(axes, packet["start"], strict=True)) | fixed


def _matches(pose, name, record):
    from remote_execution.contract import digest

    target = record["expected_poses"][name]
    identity = record["observed_pose_identity"]
    units = {j["name"]: j["unit"] for j in identity["joints"]}
    source = pose.get("import_provenance") or {}
    return (
        pose.get("joints") == target
        and pose.get("identity") in (None, identity)
        and source.get("kind") == "received-pose-copy/1"
        and source.get("observed_target_model_sha256") == identity["model_sha256"]
        and source.get("target_sha256") == digest(dict(joints=target, units=units))
        and any(
            row["sha256"] == record["sha256"] and row["package_id"] == record["package_id"]
            for row in source["sources"]
        )
    )


def _batch(record, poses, gears):
    from remote_execution.contract import digest

    missing, changed, pending = [], [], []
    for name in record["expected_poses"]:
        if name not in poses:
            missing.append(name)
            changed.append(name)
        elif not _matches(poses[name], name, record):
            changed.append(name)
        elif poses[name].get("identity") is None:
            pending.append(name)
    return dict(
        id=record["sha256"],
        package_id=record["package_id"],
        label=record["label"],
        bundle=record.get("bundle"),
        steps=record["steps"],
        expected_poses=record["expected_poses"],
        observed_pose_identity=record["observed_pose_identity"],
        fixed_axis_snapshot=record["fixed_axis_snapshot"],
        source_preview_only=True,
        changed_poses=changed,
        missing_poses=missing,
        pending_model_review=pending,
        missing_gears=sorted({s["gear"] for s in record["steps"]} - gears),
        review_id=digest([record, sorted(pending)]) if pending and not changed else None,
    )


def catalog(receiver):
    if not enabled(receiver):
        raise ValueError("未启用接收位姿同步")
    c = receiver.console
    # Only copy the snapshot under the console lock. Signature checks and receipt
    # store I/O must not stall feedback updates or stop commands.
    with c._lock:
        store = c.poses
        if store is None:
            return dict(sequences=[], gears=[])
        with store._lock:
            poses = dict(store._poses)
            identity = store.identity
        gears = {g.name: g.label for g in c.config.gears}
    rows = []
    paths = receiver.pose_library.root.glob("*.json")
    for path in sorted(paths, key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True):
        try:
            record = json.loads(path.read_bytes())
            if record["source_preview_only"] is False:
                continue  # Formal packages always use the existing ledger and start command.
            zero = _source(receiver, record, path.stem)
            batch = _batch(record, poses, gears.keys())
            batch["experiment_zero"] = zero
        except ExpiredPreview:
            batch = dict(
                id=path.stem,
                package_id=record["package_id"],
                label=record["label"],
                steps=[],
                source_error="预览包已过期，请在 18141 重新发送。",
            )
        except (ValueError, KeyError, TypeError, AttributeError, OSError, sqlite3.Error):
            # A broken import cannot hide the rest of the inbox or become selectable.
            batch = dict(
                id=path.stem,
                package_id="",
                label="异常记录 " + path.stem[:8],
                steps=[],
                source_error="无法核验原包、有效期或导入记录，请核对回执。",
            )
        rows.append(batch)
    return dict(
        sequences=rows,
        identity=identity,
        imported_pose_names=[
            name
            for name, pose in poses.items()
            if (pose.get("import_provenance") or {}).get("kind") == "received-pose-copy/1"
        ],
        gears=[dict(name=k, label=v) for k, v in gears.items()],
    )


def _read(receiver, sequence_id):
    if not enabled(receiver):
        raise ValueError("未启用接收位姿同步")
    from remote_execution.contract import sha_value

    sha_value(sequence_id)
    try:
        record = json.loads((receiver.pose_library.root / (sequence_id + ".json")).read_bytes())
        _source(receiver, record, sequence_id)
    except (OSError, sqlite3.Error, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("无法核验原包或导入记录，请刷新后核对") from exc
    return record


def _check(c, store, record):
    if (
        not c.model
        or record["observed_pose_identity"] != store.identity
        or store.identity != c.pose_identity()
    ):
        raise ValueError("控制模型已变化，请刷新后重新核对")
    batch = _batch(record, store._poses, {g.name for g in c.config.gears})
    if batch["changed_poses"]:
        raise ValueError("位姿已删除、覆盖或改变，请重新核对")
    return batch


def review(receiver, connection, body):
    """Bind all still-pending imported copies in one PoseStore transaction."""
    if set(body) != {"package_id", "sequence_id", "review_id"}:
        raise ValueError("只接受接收包、序列和核对清单编号")
    record = _read(receiver, body["sequence_id"])
    c = receiver.console
    with c._lock:
        c._require_lease(connection)
        if (
            c._execution is not None
            or c._sequence is not None
            or c._mode_busy
            or c._enable_busy
            or c._jog_busy
            or c._scope_busy
            or c._authority_unknown
        ):
            raise ValueError("操作台忙或状态不明，请空闲后重新核对")
        store = c._pose_store()
        with store._lock:
            batch = _check(c, store, record)
            pending = batch["pending_model_review"]
            if (
                not pending
                or body["package_id"] != batch["package_id"]
                or body["review_id"] != batch["review_id"]
            ):
                raise ValueError("待核对清单已变化，请刷新后重新核对")
            poses = dict(store._poses)
            for name, target in record["expected_poses"].items():
                c._check_target(target)
                if name in pending:
                    poses[name] = dict(poses[name], identity=store.identity)
            if json.loads(store._path.read_bytes()).get("poses") != store._poses:
                raise ValueError("磁盘位姿库已变化，请先对账")
            c._require_lease(connection)
            store._write(poses)
            store._poses = poses
        return dict(sequence_id=batch["id"], reviewed=len(pending), motion_started=False)


def preview(receiver, steps, sequence_id):
    """Recheck even reviewed copies before planning, including after a manual overwrite."""
    record = _read(receiver, sequence_id)
    c = receiver.console
    with c._lock:
        store = c._pose_store()
        with store._lock:
            batch = _check(c, store, record)
            if batch["pending_model_review"]:
                raise ValueError("请先核对本批次位姿")
            expected = batch["steps"]
            if batch["missing_gears"] and steps:
                # Only missing gears allow one explicit replacement for the entire batch.
                expected = [dict(s, gear=steps[0]["gear"]) for s in expected]
            if steps != expected:
                raise ValueError("所选批次与导入记录不一致，请重新载入")
        return c.preview_sequence(steps)
