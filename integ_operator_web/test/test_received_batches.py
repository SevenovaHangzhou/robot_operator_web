"""Exercise the optional receiver boundary with ordinary PoseStore files and no driver."""

import hashlib
import json
import re
import sys
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_arm_console import setup  # noqa: F401

from integ_operator_web.arm import received_batches
from integ_operator_web.arm.commands import ArmCommands
from integ_operator_web.arm.poses import PoseStore


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    def verify(envelope, keys):
        if envelope["sha256"] != digest(envelope["payload"]):
            raise ValueError("invalid receipt")
        return envelope["payload"]

    def sha(value):
        if not re.fullmatch("[a-f0-9]{64}", value):
            raise ValueError("invalid id")

    def validate(packet, recipient):
        if not packet["preview_only"] or packet["recipient"] != recipient or packet.get("expired"):
            raise ValueError("invalid preview")

    monkeypatch.setitem(
        sys.modules,
        "remote_execution",
        SimpleNamespace(inspection=SimpleNamespace(validate=validate)),
    )
    monkeypatch.setitem(
        sys.modules,
        "remote_execution.contract",
        SimpleNamespace(verified=verify, sha_value=sha, digest=digest),
    )
    identity = dict(
        robot_id="test",
        model_sha256="model",
        joints=[dict(name="a", unit="rad"), dict(name="z", unit="m")],
    )
    steps = [
        dict(name=name, gear="slow", dwell_s=i)
        for i, name in enumerate(["start", "other", "start"])
    ]
    targets = {"start": {"a": 0, "z": 0.1}, "other": {"a": 0.2, "z": 0.1}}
    packet = dict(
        package_id="PREVIEW_mock",
        expires_at=4_000_000_000,
        label="group",
        preview_only=True,
        recipient="test",
        joint_names=["a"],
        start=[0],
        units={"position": ["rad"]},
        steps=[dict(s, target=[targets[s["name"]]["a"]]) for s in steps],
    )
    sid = digest(packet)
    envelope = dict(payload=packet, sha256=sid)
    library = tmp_path / "imports"
    library.mkdir()
    path = library / (sid + ".json")
    record = dict(
        schema="received-pose-sequence/1",
        sha256=sid,
        package_id=packet["package_id"],
        label=packet["label"],
        steps=steps,
        observed_pose_identity=identity,
        source_preview_only=True,
        expected_poses=targets,
        fixed_axis_snapshot={"z": 0.1},
    )
    path.write_text(json.dumps(record))
    store = PoseStore(tmp_path / "poses.json", ["a", "z"], identity)
    for name, target in targets.items():
        origin = dict(
            kind="received-pose-copy/1",
            observed_target_model_sha256="model",
            target_sha256=digest(dict(joints=target, units={"a": "rad", "z": "m"})),
            sources=[dict(sha256=sid, package_id=packet["package_id"])],
        )
        store._poses[name] = dict(joints=target, identity=None, import_provenance=origin)
    store.save("manual", [0, 0.1])
    console = SimpleNamespace(
        poses=store,
        _lock=RLock(),
        _execution=None,
        _sequence=None,
        _enable_busy=False,
        _scope_busy=False,
        _mode_busy=False,
        _jog_busy=False,
        _authority_unknown=False,
        model=True,
        pose_identity=lambda: identity,
        _pose_store=lambda: store,
        _check_target=Mock(),
        _require_lease=Mock(),
        preview_sequence=Mock(return_value=dict(valid=True, preview_id="plan")),
        run_sequence=Mock(),
        config=SimpleNamespace(gears=[SimpleNamespace(name="slow", label="slow")]),
    )
    receiver = SimpleNamespace(
        pose_library=SimpleNamespace(enabled=True, root=library),
        inspection=SimpleNamespace(get=lambda pid: envelope),
        config={"recipient": "test"},
        keys={},
        console=console,
    )
    commands = ArmCommands(console, None, None, None, None, lambda: receiver)
    row = received_batches.catalog(receiver)["sequences"][0]
    body = dict(package_id=packet["package_id"], sequence_id=sid, review_id=row["review_id"])
    return SimpleNamespace(
        receiver=receiver,
        commands=commands,
        body=body,
        row=row,
        store=store,
        console=console,
        targets=targets,
        identity=identity,
        packet=packet,
        sid=sid,
        library=library,
        path=path,
        record=record,
        steps=steps,
    )


def test_atomic_review_and_manual_preview(inbox):
    i = inbox
    assert i.row["experiment_zero"] == {"a": 0, "z": 0.1}
    assert len(i.row["pending_model_review"]) == 2
    request = dict(steps=i.steps, received_id=i.sid)
    with pytest.raises(ValueError, match="核对"):
        i.commands.command("preview_sequence", "owner", request)
    assert i.commands.command("review_received_poses", "owner", i.body) == dict(
        reviewed=2, sequence_id=i.sid, motion_started=False
    )
    assert not received_batches.catalog(i.receiver)["sequences"][0]["pending_model_review"]
    assert i.store.get("manual") == i.store.get("start")
    with pytest.raises(ValueError, match="清单"):
        i.commands.command("review_received_poses", "owner", i.body)
    assert i.commands.command("preview_sequence", "owner", request)["valid"]
    with pytest.raises(ValueError, match="预览"):
        i.commands.command("run_sequence", "owner", request)
    with pytest.raises(ValueError, match="不一致"):
        i.commands.command("preview_sequence", "owner", dict(request, steps=i.steps[:-1]))
    i.store.save("other", [0.2, 0.1], overwrite=True)  # Same values, manual ownership.
    with pytest.raises(ValueError, match="覆盖"):
        i.commands.command("run_sequence", "owner", dict(request, preview_id="plan"))
    assert "other" not in received_batches.catalog(i.receiver)["imported_pose_names"]
    i.console.run_sequence.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    [
        "stale",
        "lease",
        "busy",
        "scope",
        "entry",
        "model",
        "target",
        "disk",
        "source",
        "disabled",
        "extra",
        "path",
    ],
)
def test_rejected_reviews_never_partially_bind(inbox, fault):
    i = inbox
    if fault == "stale":
        i.body["review_id"] = "0" * 64
    if fault == "lease":
        i.console._require_lease.side_effect = [None, ValueError("lost")]
    if fault == "busy":
        i.console._sequence = {}
    if fault == "scope":
        i.console._scope_busy = True
    if fault == "entry":
        i.commands.entry = "jog"
    if fault == "model":
        i.console.pose_identity = lambda: dict(i.identity, robot_id="other")
    if fault == "target":
        i.console._check_target.side_effect = [None, ValueError("limits")]
    if fault == "disk":
        i.store._path.write_text('{"poses":{}}')
    if fault == "source":
        i.packet["start"] = [1]
    if fault == "disabled":
        i.receiver.pose_library.enabled = False
    if fault == "extra":
        i.body["steps"] = i.steps
    if fault == "path":
        i.body["sequence_id"] = "../bad"
    before = i.store._path.read_bytes()
    with pytest.raises(ValueError):
        i.commands.command("review_received_poses", "owner", i.body)
    assert i.store._path.read_bytes() == before
    assert all(i.store._poses[n]["identity"] is None for n in i.targets)
    i.console.run_sequence.assert_not_called()


def test_archive_damaged_record_and_exclude_formal_packages(inbox):
    i = inbox
    (i.library / "broken.json").write_text("{")
    (i.library / "formal.json").write_text(json.dumps(dict(i.record, source_preview_only=False)))
    rows = received_batches.catalog(i.receiver)["sequences"]
    assert len(rows) == 2 and sum("source_error" in b for b in rows) == 1
    i.record["steps"][1]["dwell_s"] = 10
    i.path.write_text(json.dumps(i.record))
    assert all("source_error" in b for b in received_batches.catalog(i.receiver)["sequences"])
    with pytest.raises(ValueError, match="变化"):
        i.commands.command("review_received_poses", "owner", i.body)


def test_expired_copy_keeps_its_label_but_cannot_be_reviewed(inbox, monkeypatch):
    monkeypatch.setattr(received_batches, "time", SimpleNamespace(time=lambda: 4_000_000_000))
    row = received_batches.catalog(inbox.receiver)["sequences"][0]
    assert row["label"] == inbox.packet["label"] and "过期" in row["source_error"]
    with pytest.raises(ValueError, match="过期"):
        inbox.commands.command("review_received_poses", "owner", inbox.body)


def test_received_catalog_preserves_preview_bundle_order_marker(inbox):
    inbox.record["bundle"] = {"id": "BUNDLE_demo", "index": 2, "total": 3, "label": "整组动作包"}
    inbox.path.write_text(json.dumps(inbox.record))
    row = received_batches.catalog(inbox.receiver)["sequences"][0]
    assert row["bundle"] == inbox.record["bundle"]


def test_opt_in_catalog_requires_login_and_serves_native_library(monkeypatch, inbox, setup):
    from test_arm_page import WEB, build, login, run

    console, _, _ = setup
    monkeypatch.setenv("ROBOT_EXPERIMENT_RECEIVER_CONFIG", "test")
    receiver = inbox.receiver
    receiver.attach = Mock()
    monkeypatch.setitem(
        sys.modules, "remote_execution.receiver", SimpleNamespace(configured=lambda _: receiver)
    )
    app, _ = build(console)

    async def scenario(client):
        assert (await client.get("/api/arm/received-batches")).status == 401
        assert await login(client) == 200
        response = await client.get("/api/arm/received-batches")
        assert response.headers["Cache-Control"] == "no-store"
        assert (await response.json())["sequences"] == [inbox.row]
        library = await client.get("/arm/sequence-library.mjs")
        assert await library.read() == (WEB / "sequence-library.mjs").read_bytes()

    run(app, scenario)
